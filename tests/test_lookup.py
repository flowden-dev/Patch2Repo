import pytest
from conftest import run

from patch2repo import cancel, lookup
from patch2repo.lookup import Place, Workspace, added_lines, source_text
from patch2repo.patch import Patch

FILES = {
    "src/hub.hpp": (
        "#pragma once\n\nclass Hub {\npublic:\n    // stores a value\n"
        "    void record(int value);\n    int size() const;\n    int count = 0;\n};\n"
    ),
    "src/hub.cpp": (
        '#include "hub.hpp"\n\nvoid Hub::record(int value) {\n    count += value;\n}\n\n'
        "int Hub::size() const {\n    return count;\n}\n"
    ),
    "src/main.cpp": (
        '#include "hub.hpp"\n\nint main() {\n    Hub hub;\n    hub.record(1);\n'
        "    // record is called once\n    return hub.size();\n}\n"
    ),
    "src/list.hpp": "#pragma once\n\nclass List {\npublic:\n    int size() const;\n};\n",
    "tools/report.py": 'def record(value):\n    """Another one."""\n    return value\n',
    "ignored/build.cpp": "void f(Hub& h) { h.record(3); }\n",
    ".gitignore": "ignored/\n",
}
CHANGED = {
    "src/hub.hpp": FILES["src/hub.hpp"].replace("int value);", "int value, bool force);"),
    "src/hub.cpp": FILES["src/hub.cpp"].replace("int value) {", "int value, bool force) {"),
}


@pytest.fixture
def workspace(repo, engine):
    for path, text in FILES.items():
        target = repo / path
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", "hub")
    for path, text in CHANGED.items():
        (repo / path).write_text(text, encoding="utf-8", newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    return Workspace(engine.git, engine.review(repo, Patch.parse(raw, "hub.patch")))


def place(path, needle, name, after=True, files=None):
    text = {**FILES, **CHANGED, **(files or {})}[path]
    at = text.index(needle) + needle.index(name)
    line = text.count("\n", 0, at) + 1
    return Place(path, line, at - (text.rfind("\n", 0, at) + 1), after)


def test_declaration_comes_from_the_patched_version(workspace):
    found = workspace.describe(place("src/main.cpp", "hub.record", "record"))
    best = found.declarations[0]
    assert best.path in ("src/hub.hpp", "src/hub.cpp")
    assert "bool force" in best.signature
    assert best.doc == "stores a value"
    assert best.changed
    assert {d.path for d in found.declarations} == {"src/hub.hpp", "src/hub.cpp"}


def test_forgotten_caller_is_marked(workspace):
    found = workspace.find(place("src/hub.cpp", "Hub::record", "record"))
    assert [(u.path, u.line, u.changed) for u in found.untouched] == [("src/main.cpp", 5, False)]
    assert found.untouched[0].scope == "main"
    assert {u.path for u in found.references if u.declaration} == {"src/hub.hpp", "src/hub.cpp"}
    assert found.in_text == 1
    assert not found.limited
    # neither another language nor ignored files belong to it
    assert found.elsewhere == 1
    assert not [d for d in found.declarations if d.path.endswith(".py")]
    assert not [u for u in found.references if u.path.startswith("ignored/")]


def test_header_that_the_patch_forgets(repo, engine, workspace):
    text = CHANGED["src/hub.cpp"]
    (repo / "src/hub.cpp").write_text(text, encoding="utf-8", newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    space = Workspace(engine.git, engine.review(repo, Patch.parse(raw, "half.patch")))
    found = space.find(place("src/hub.cpp", "Hub::record", "record"))
    assert [(u.path, u.declaration) for u in found.untouched] == [
        ("src/hub.hpp", True),
        ("src/main.cpp", False),
    ]


def test_member_of_the_right_class_wins(workspace):
    found = workspace.describe(place("src/main.cpp", "hub.size", "size"))
    assert found.declarations[0].container == "Hub"


def test_local_names_stay_local(workspace):
    found = workspace.find(place("src/hub.cpp", "count += value", "value"))
    assert found.declarations[0].kind == "parameter"
    assert [(u.path, u.line) for u in found.references] == [("src/hub.cpp", 3), ("src/hub.cpp", 4)]


def test_words_without_a_declaration(workspace):
    assert workspace.find(place("src/main.cpp", "return hub", "return")).problem == "keyword"
    assert workspace.find(Place("src/main.cpp", 2, 0)).problem == "word"
    assert workspace.find(Place("missing.cpp", 1, 0)).problem == "language"
    assert workspace.find(Place(".gitignore", 1, 0)).problem == "language"
    assert workspace.find(Place("src/main.cpp", 900, 40)).problem == "word"


def test_name_that_the_patch_removes(repo, engine):
    old = "int old_name() {\n    return 1;\n}\n\nint main() {\n    return old_name();\n}\n"
    (repo / "hello.cpp").write_text(old, newline="\n")
    run(repo, "commit", "-qam", "names")
    (repo / "hello.cpp").write_text("int main() {\n    return 1;\n}\n", newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    space = Workspace(engine.git, engine.review(repo, Patch.parse(raw, "p.patch")))
    found = space.find(Place("hello.cpp", 6, 12, after=False))
    assert found.name == "old_name"
    assert found.declarations[0].removed
    assert found.declarations[0].line == 1


def test_unicode_paths_and_untracked_files_are_searched(workspace, repo):
    folder = repo / "größe"
    folder.mkdir()
    (folder / "neu ü.cpp").write_text('#include "hub.hpp"\nvoid g(Hub& h) { h.record(9); }\n')
    found = workspace.find(place("src/hub.cpp", "Hub::record", "record"))
    assert "größe/neu ü.cpp" in {u.path for u in found.untouched}


def test_limits_are_reported(workspace, repo, monkeypatch):
    calls = "void many(Hub& h) {\n" + "    h.record(1);\n" * 60 + "}\n"
    (repo / "src" / "many.cpp").write_text(calls)
    monkeypatch.setattr(lookup, "MAX_REFERENCES", 20)
    found = workspace.find(place("src/hub.cpp", "Hub::record", "record"))
    assert found.limited
    assert len(found.references) == 20


def test_a_search_can_be_cancelled(workspace):
    token = cancel.Token()
    token.cancel()
    before = cancel.current.set(token)
    try:
        with pytest.raises(cancel.Cancelled):
            workspace.find(place("src/hub.cpp", "Hub::record", "record"))
    finally:
        cancel.current.reset(before)


def test_text_helpers():
    assert added_lines("a\nb\nc\n", "a\nx\nb\nc\ny\n") == {2, 5}
    assert source_text(b"a\0b") is None
    assert source_text(b"\xff\xfea\0") == "a"
    assert source_text(b"a\r\nb") == "a\nb"
    assert source_text(None) is None

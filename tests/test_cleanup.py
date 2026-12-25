import pytest
from conftest import run

from patch2repo import cleanup
from patch2repo.cleanup import new_comments, without
from patch2repo.patch import Patch, PatchError

OLD = """#include <vector>

// adds two numbers
int add(int a, int b) {
    return a + b;
}
"""
NEW = """#include <vector>

// adds two numbers
int add(int a, int b) {
    // check the input first
    if (a < 0) /* negative */ {
        return 0;  // nothing to add
    }
    const char* url = "http://example.com"; // the // address

    /* Several
       lines */
    return a + b;
}
"""
CLEAN = """#include <vector>

// adds two numbers
int add(int a, int b) {
    if (a < 0) {
        return 0;
    }
    const char* url = "http://example.com";

    return a + b;
}
"""


def strip(path, before, after):
    return without(path, before, after, new_comments(path, before, after))


def test_only_new_comments_are_found_and_removed():
    found = new_comments("a.cpp", OLD, NEW)
    assert [(c.line, c.last, c.text) for c in found] == [
        (5, 5, "check the input first"),
        (6, 6, "negative"),
        (7, 7, "nothing to add"),
        (9, 9, "the // address"),
        (11, 12, "Several\nlines"),
    ]
    assert strip("a.cpp", OLD, NEW) == CLEAN


def test_one_comment_can_be_removed_alone():
    found = new_comments("a.cpp", OLD, NEW)
    text = without("a.cpp", OLD, NEW, found[:1])
    assert "check the input" not in text
    assert "/* negative */" in text
    assert text.count("\n") == NEW.count("\n") - 1


def test_moved_and_reworded_comments_are_old():
    moved = OLD.replace("// adds two numbers\n", "") + "\n// adds two numbers\n"
    assert new_comments("a.cpp", OLD, moved) == ()
    reworded = OLD.replace("adds two numbers", "adds two whole numbers")
    assert new_comments("a.cpp", OLD, reworded) == ()
    indented = OLD.replace("// adds two numbers", "    // adds two numbers")
    assert new_comments("a.cpp", OLD, indented) == ()


def test_a_new_file_has_only_new_comments():
    assert len(new_comments("a.cpp", "", NEW)) == 6


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("a.py", "import os  # noqa: F401"),
        ("a.py", "x = 1  # type: ignore"),
        ("a.py", "#!/usr/bin/env python"),
        ("a.cpp", "int x;  // NOLINT"),
        ("a.cpp", "// SPDX-License-Identifier: MIT"),
        ("a.cpp", "// clang-format off"),
        ("a.cs", "// ReSharper disable once All"),
        ("a.js", "// eslint-disable-next-line"),
        ("a.sql", "SELECT /*+ INDEX(a b) */ 1;"),
    ],
)
def test_comments_that_tools_read_stay(path, line):
    assert new_comments(path, "", f"{line}\n") == ()


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        ("a.py", "x = '# no'  # yes\n", "x = '# no'\n"),
        ("a.py", 'def f():\n    """Doc # one."""\n    # two\n    return 1\n', None),
        ("a.sql", "SELECT 1; -- one\n/* two */\nSELECT '-- no';\n", "SELECT 1;\nSELECT '-- no';\n"),
        ("a.au3", "Local $a = 1 ; one\n; two\n", "Local $a = 1\n"),
        ("CMakeLists.txt", "# one\nproject(a) # two\n", "project(a)\n"),
        ("a.vcxproj", "<a>\n  <!-- one -->\n  <b/>\n</a>\n", "<a>\n  <b/>\n</a>\n"),
        ("a.js", 'const a = "//x"; // one\n', 'const a = "//x";\n'),
        ("a.cpp", "f(a /* one */, b);\n", "f(a, b);\n"),
        ("a.cpp", "int/**/x;\n", "int x;\n"),
        ("a.cpp", "a = b;\n// one", "a = b;\n"),
        ("a.py", "x = 1  # one", "x = 1"),
        ("a.py", "# one\n# two\n", ""),
        ("a.cpp", "int a;\n\n// one\n\nint b;\n", "int a;\n\nint b;\n"),
    ],
)
def test_languages(path, text, expected):
    if expected is None:
        expected = text.replace("    # two\n", "")
    assert strip(path, "", text) == expected


@pytest.mark.parametrize("path", ["a.md", "a.txt", "a.json", "a.unknown"])
def test_files_without_code_have_no_comments(path):
    assert new_comments(path, "", "# heading\n// text\n") == ()


def test_code_that_would_change_is_refused(monkeypatch):
    found = new_comments("a.cpp", OLD, NEW)
    monkeypatch.setattr(cleanup, "_same_code", lambda *_: False)
    with pytest.raises(PatchError, match="without changing code"):
        without("a.cpp", OLD, NEW, found)


def test_whole_patch_is_rebuilt_without_new_comments(repo, engine):
    (repo / "hello.cpp").write_bytes(OLD.encode())
    (repo / "keep.bin").write_bytes(b"\0\1")
    windows = "Größe = 1\r\n"
    (repo / "text.py").write_bytes(windows.encode("cp1252"))
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "more")
    (repo / "hello.cpp").write_bytes(NEW.encode())
    (repo / "keep.bin").write_bytes(b"\0\2")
    (repo / "text.py").write_bytes((windows + "x = 2  # zwei\r\n").encode("cp1252"))
    (repo / "only.cpp").write_bytes(b"// just words\n")
    run(repo, "add", "-N", "only.cpp")
    raw = run(repo, "diff", "--binary")
    run(repo, "rm", "-q", "--cached", "only.cpp")
    (repo / "only.cpp").unlink()
    run(repo, "checkout", "--", ".")

    review = engine.review(repo, Patch.parse(raw, "p.patch"))
    found = cleanup.find(review)
    assert {item.path for item in found} == {"hello.cpp", "text.py", "only.cpp"}
    chosen = {item.index: item.comments for item in found}
    contents, kept = cleanup.cleaned(review, chosen, found)
    assert not kept
    result = engine.rebuild_files(review, contents)
    again = engine.review(repo, result)
    after = {state.path: state.content for state in again.after}
    assert after["hello.cpp"] == CLEAN.encode()
    assert after["text.py"] == (windows + "x = 2\r\n").encode("cp1252")
    assert after["keep.bin"] == b"\0\2"
    assert after["only.cpp"] == b""
    assert not run(repo, "status", "--porcelain")
    assert cleanup.find(again) == []


def test_file_that_ends_up_unchanged_leaves_the_patch(repo, engine):
    base = (repo / "hello.cpp").read_text()
    (repo / "hello.cpp").write_text("// new\n" + base, newline="\n")
    (repo / "b.cpp").write_text("int b;\n", newline="\n")
    run(repo, "add", "-N", "b.cpp")
    raw = run(repo, "diff", "--binary")
    run(repo, "rm", "-q", "--cached", "b.cpp")
    (repo / "b.cpp").unlink()
    run(repo, "checkout", "--", ".")
    review = engine.review(repo, Patch.parse(raw, "p.patch"))
    found = cleanup.find(review)
    contents, _ = cleanup.cleaned(review, {i.index: i.comments for i in found}, found)
    assert [c.path for c in engine.rebuild_files(review, contents).files] == ["b.cpp"]


def test_patch_with_nothing_but_comments_is_refused(repo, engine):
    base = (repo / "hello.cpp").read_text()
    (repo / "hello.cpp").write_text("// new\n" + base, newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    review = engine.review(repo, Patch.parse(raw, "p.patch"))
    found = cleanup.find(review)
    contents, _ = cleanup.cleaned(review, {i.index: i.comments for i in found}, found)
    with pytest.raises(PatchError, match="change nothing"):
        engine.rebuild_files(review, contents)

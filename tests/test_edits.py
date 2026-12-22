"""Editing the result of a patch and saving it back into the patch."""

import zipfile

import pytest
from conftest import run

from patch2repo.edits import edit_blocker, editable
from patch2repo.patch import Patch, PatchError, replace_block
from patch2repo.sources import expand, save_patch


@pytest.mark.parametrize(
    "content,newline,encoding",
    [
        (b"a\nb\n", "\n", "utf-8"),
        (b"a\r\nb\r\n", "\r\n", "utf-8"),
        (b"\xef\xbb\xbfa\r\n\xc3\xa4\r\n", "\r\n", "utf-8"),
        (b"caf\xe9\n", "\n", "cp1252"),
        (b"no final newline", "\n", "utf-8"),
    ],
)
def test_editable_text_round_trips(content, newline, encoding):
    text = editable(content)
    assert (text.newline, text.encoding) == (newline, encoding)
    assert "\r" not in text.text
    assert text.encode(text.text) == content


@pytest.mark.parametrize(
    "content,reason",
    [
        (b"a\r\nb\n", "mixes"),
        (b"a\rb", "old Mac"),
        (b"\x00\x01", "Binary"),
        (b"\x81\x8d\x8f", "neither"),
        (None, "no content"),
    ],
)
def test_unsafe_files_are_not_editable(content, reason):
    with pytest.raises(PatchError, match=reason):
        editable(content)


def test_characters_the_encoding_cannot_hold_are_refused():
    with pytest.raises(PatchError, match="cannot be saved as cp1252"):
        editable(b"caf\xe9\n").encode("caf\u00e9 \u2603\n")


def two_files(repo):
    (repo / "notes.txt").write_text("one\ntwo\nthree\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "notes")
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    (repo / "notes.txt").write_text("one\nTWO\nthree\n")
    (repo / "added.txt").write_text("new\n")
    run(repo, "add", "-N", ".")
    raw = run(repo, "diff", "--binary", "HEAD")
    run(repo, "reset", "-q")
    run(repo, "checkout", "--", ".")
    run(repo, "clean", "-fdq")
    return Patch.parse(
        b"From: someone\nSubject: [PATCH] two\n\n---\n" + raw + b"-- \n2.43.0\n\n", "two.patch"
    )


def test_rebuild_changes_only_the_edited_section(engine, repo):
    patch = two_files(repo)
    review = engine.review(repo, patch)
    index = next(i for i, f in enumerate(patch.files) if f.path == "hello.cpp")
    edited = b"int main() {\n    return 42;\n}\n"
    rebuilt = engine.rebuild(review, index, edited)
    assert rebuilt.data.startswith(b"From: someone\nSubject: [PATCH] two\n\n---\n")
    assert rebuilt.data.endswith(b"-- \n2.43.0\n\n")
    for old, new in zip(patch.files, rebuilt.files, strict=True):
        assert (old.raw == new.raw) == (old.path != "hello.cpp")
    fresh = engine.review(repo, rebuilt)
    assert dict((s.path, s.content) for s in fresh.after)["hello.cpp"] == edited
    assert fresh.before == review.before
    assert run(repo, "status", "--porcelain") == b""
    added = next(i for i, f in enumerate(patch.files) if f.path == "added.txt")
    again = engine.rebuild(review, added, b"newer\n")
    assert (
        dict((s.path, s.content) for s in engine.review(repo, again).after)["added.txt"]
        == b"newer\n"
    )


def test_rebuild_keeps_windows_line_endings(engine, repo):
    run(repo, "config", "core.autocrlf", "true")
    (repo / ".gitattributes").write_text("*.txt text eol=crlf\n")
    (repo / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "crlf")
    run(repo, "rm", "-q", "--cached", "crlf.txt")
    run(repo, "checkout", "-q", "HEAD", "--", "crlf.txt")
    (repo / "crlf.txt").write_bytes(b"a\r\nB\r\n")
    raw = run(repo, "diff", "--", "crlf.txt")
    run(repo, "checkout", "--", "crlf.txt")
    patch = Patch.parse(raw, "crlf.patch")
    review = engine.review(repo, patch)
    rebuilt = engine.rebuild(review, 0, b"a\r\nC\r\n")
    assert b"\r" not in rebuilt.data
    fresh = engine.review(repo, rebuilt)
    assert fresh.after[0].content == b"a\r\nC\r\n"


def test_editing_back_to_the_original_removes_the_section(engine, repo):
    patch = two_files(repo)
    review = engine.review(repo, patch)
    index = next(i for i, f in enumerate(patch.files) if f.path == "notes.txt")
    rebuilt = engine.rebuild(review, index, b"one\ntwo\nthree\n")
    assert [f.path for f in rebuilt.files] == [f.path for f in patch.files if f.path != "notes.txt"]


def test_blocked_kinds(patch):
    deleted = Patch.parse(
        b"diff --git a/x.txt b/x.txt\ndeleted file mode 100644\n--- a/x.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    )
    assert "deletes" in edit_blocker(deleted.files[0])
    assert edit_blocker(patch.files[0]) == ""


def test_replace_block_keeps_neighbors(patch):
    data = replace_block(patch, 0, patch.files[0].raw)
    assert data == patch.data


def test_save_into_file_and_bundle(tmp_path, patch):
    folder = tmp_path / "bundle"
    (folder / "changed-files").mkdir(parents=True)
    (folder / "changed-files" / "hello.cpp").write_text("old copy\n")
    (folder / "fix.patch").write_bytes(patch.data)
    source = expand(folder / "fix.patch").sources[0]
    changed = patch.data.replace(b"return 2", b"return 7")
    save_patch(source, changed, {"hello.cpp": b"seven\n"}, tmp_path / "keep")
    assert (folder / "fix.patch").read_bytes() == changed
    assert (folder / "changed-files" / "hello.cpp").read_bytes() == b"seven\n"
    assert [p.read_bytes() for p in (tmp_path / "keep").iterdir()] == [patch.data]
    with pytest.raises(PatchError, match="changed on disk"):
        save_patch(source, changed, {}, tmp_path / "keep")

    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("__README.html", "report")
        bundle.writestr("fix.patch", patch.data)
        bundle.writestr("changed-files/hello.cpp", "old copy\n")
    zipped = expand(archive).sources[0]
    save_patch(zipped, changed, {"hello.cpp": b"seven\n"}, tmp_path / "keep")
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read("fix.patch") == changed
        assert bundle.read("changed-files/hello.cpp") == b"seven\n"
        assert bundle.read("__README.html") == b"report"
    assert not list(tmp_path.glob(".*.saving"))

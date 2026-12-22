"""Opening patches from files, ZIP bundles and folders."""

import json
import os
import zipfile

import pytest

from patch2repo.notes import REPORT_NAME, report_order
from patch2repo.patch import PatchError
from patch2repo.sources import MAX_SOURCES, expand

PATCH = (
    b"diff --git a/hello.cpp b/hello.cpp\n--- a/hello.cpp\n+++ b/hello.cpp\n"
    b"@@ -1,3 +1,3 @@\n int main() {\n-    return 1;\n+    return 2;\n }\n"
)


def report(*commits) -> bytes:
    data = {
        "title": "Bundle",
        "commits": [{"patch": name, "message": message} for name, message in commits],
    }
    text = json.dumps(data).replace("<", "\\u003c")
    return f'<script type="application/json" id="report-data">{text}</script>'.encode()


def bundle(path, members: dict[str, bytes]):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_single_patch_file_keeps_its_report(tmp_path):
    (tmp_path / "fix.patch").write_bytes(PATCH)
    (tmp_path / REPORT_NAME).write_bytes(report(("fix.patch", "Return two")))
    result = expand(tmp_path / "fix.patch")
    assert [s.name for s in result.sources] == ["fix.patch"]
    assert result.sources[0].notes.commit == "Return two"
    assert result.sources[0].file == tmp_path / "fix.patch"


def test_zip_bundle_uses_report_order_and_skips_changed_files(tmp_path):
    archive = bundle(
        tmp_path / "bundle.zip",
        {
            REPORT_NAME: report(("b-second.patch", "Second"), ("a-first.patch", "First")),
            "a-first.patch": PATCH,
            "b-second.patch": PATCH,
            "changed-files/tests/fixture.patch": PATCH,
            "database-upgrades/app-upgrade.sql": b"select 1;",
        },
    )
    result = expand(archive)
    assert [s.name for s in result.sources] == ["b-second.patch", "a-first.patch"]
    assert [s.notes.commit for s in result.sources] == ["Second", "First"]
    assert all(s.archive == archive for s in result.sources)
    assert result.sources[0].key != result.sources[1].key
    assert "bundle.zip › b-second.patch" in result.sources[0].location
    assert not result.warnings


def test_zip_with_a_wrapping_folder_and_natural_order(tmp_path):
    archive = bundle(
        tmp_path / "wrapped.zip",
        {
            "bundle/10-last.patch": PATCH,
            "bundle/2-second.patch": PATCH,
            "bundle/1-first.patch": PATCH,
            "bundle/deeper/ignored.patch": PATCH,
            "__MACOSX/bundle/._1-first.patch": b"junk",
        },
    )
    names = [s.name for s in expand(archive).sources]
    assert names == ["1-first.patch", "2-second.patch", "10-last.patch"]


def test_zip_reports_unreadable_members_and_keeps_the_rest(tmp_path):
    archive = bundle(
        tmp_path / "mixed.zip",
        {"good.patch": PATCH, "broken.patch": b"not a patch", "../escape.patch": PATCH},
    )
    result = expand(archive)
    assert [s.name for s in result.sources] == ["good.patch"]
    assert any("broken.patch" in w for w in result.warnings)


@pytest.mark.parametrize(
    "members,message",
    [({"readme.txt": b"x"}, "No .patch"), ({"broken.patch": b"x"}, "broken.patch")],
)
def test_zip_without_usable_patches_is_refused(tmp_path, members, message):
    with pytest.raises(PatchError, match=message):
        expand(bundle(tmp_path / "empty.zip", members))


def test_damaged_zip_is_refused_clearly(tmp_path):
    path = tmp_path / "damaged.zip"
    path.write_bytes(b"PK\x03\x04 truncated")
    with pytest.raises(PatchError, match="not a readable ZIP"):
        expand(path)


def test_encrypted_member_is_skipped(tmp_path):
    archive = bundle(tmp_path / "secret.zip", {"open.patch": PATCH, "secret.patch": PATCH})
    data = bytearray(archive.read_bytes())
    with zipfile.ZipFile(archive) as reader:
        info = reader.getinfo("secret.patch")
    # set the encryption flag in the local and central headers of that member
    local = info.header_offset + 6
    data[local] |= 1
    central = data.rfind(b"PK\x01\x02")
    data[central + 8] |= 1
    archive.write_bytes(bytes(data))
    result = expand(archive)
    assert [s.name for s in result.sources] == ["open.patch"]
    assert any("encrypted" in w for w in result.warnings)


def test_folder_takes_the_shallowest_patches_and_skips_noise(tmp_path):
    folder = tmp_path / "Downloads"
    (folder / "bundle").mkdir(parents=True)
    (folder / "bundle" / "02-b.patch").write_bytes(PATCH)
    (folder / "bundle" / "01-a.patch").write_bytes(PATCH)
    (folder / "bundle" / "changed-files" / "deep").mkdir(parents=True)
    (folder / "bundle" / "changed-files" / "x.patch").write_bytes(PATCH)
    (folder / ".git").mkdir()
    (folder / ".git" / "hidden.patch").write_bytes(PATCH)
    result = expand(folder)
    assert [s.name for s in result.sources] == ["01-a.patch", "02-b.patch"]


def test_folder_without_patches_and_too_many_patches(tmp_path):
    with pytest.raises(PatchError, match="No .patch"):
        expand(tmp_path)
    for i in range(MAX_SOURCES + 3):
        (tmp_path / f"{i:03d}.patch").write_bytes(PATCH)
    result = expand(tmp_path)
    assert len(result.sources) == MAX_SOURCES
    assert any(f"first {MAX_SOURCES}" in w for w in result.warnings)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_folder_scan_does_not_follow_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "elsewhere.patch").write_bytes(PATCH)
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "link").symlink_to(outside, target_is_directory=True)
    (folder / "linked.patch").symlink_to(outside / "elsewhere.patch")
    with pytest.raises(PatchError, match="No .patch"):
        expand(folder)


def test_report_order_lists_commits_then_repositories():
    html = report(("b.patch", "B"), ("A.patch", "A"))
    assert report_order(html) == ["b.patch", "a.patch"]
    assert report_order(b"<html>no data</html>") == []

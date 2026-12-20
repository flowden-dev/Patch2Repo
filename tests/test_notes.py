import json

from conftest import run

from patchtorepo.notes import REPORT_NAME, load, parse_email, parse_report

REPORT = {
    "schema": 1,
    "title": "Fix the parser",
    "status": {"state": "incomplete", "note": "One check could not run."},
    "attention": [
        {"level": "required", "text": "Run `migrate.sql` first.", "command": "migrate.sql"},
        {"level": "info", "text": "Default timeout is now 30 s."},
        "ignored",
    ],
    "summary": [{"label": "core", "text": "Parser accepts tabs."}],
    "problems": [{"state": "limitation", "text": "Not tested on Windows."}],
    "checks": [{"name": "Unit tests (3)", "result": "passed"}],
    "repositories": [{"name": "core", "patch": "core.patch"}],
    "commits": [{"patch": "core.patch", "message": "Accept tabs in the parser\r\n\r\nBody."}],
}


def html(data) -> bytes:
    text = json.dumps(data).replace("<", "\\u003c")
    return f'<html><script type="application/json" id="report-data">{text}</script></html>'.encode()


def test_report_for_this_patch_is_parsed():
    notes = parse_report(html(REPORT), "CORE.patch")
    assert notes.title == "Fix the parser"
    assert notes.state == "incomplete"
    assert notes.required == 1
    assert [i.level for i in notes.todo] == ["required", "info"]
    assert notes.todo[0].command == "migrate.sql"
    assert notes.summary[0].label == "core"
    assert notes.problems[0].level == "limitation"
    assert notes.checks[0].level == "passed"
    assert notes.commit == "Accept tabs in the parser\n\nBody."
    assert notes.subject == "Accept tabs in the parser"


def test_report_for_another_patch_or_broken_data_is_ignored():
    assert parse_report(html(REPORT), "other.patch") is None
    assert parse_report(b"<html>no data</html>", "core.patch") is None
    broken = b'<script type="application/json" id="report-data">{not json</script>'
    assert parse_report(broken, "core.patch") is None
    assert parse_report(html(["not", "an", "object"]), "core.patch") is None


def test_report_text_with_markup_stays_data():
    data = {**REPORT, "title": "<b>bold</b> & <script>alert(1)</script>"}
    notes = parse_report(html(data), "core.patch")
    assert notes.title == "<b>bold</b> & <script>alert(1)</script>"


def test_format_patch_message(repo):
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 4;\n}\n")
    run(repo, "commit", "-qam", "Return four\n\nThe caller expects four.")
    raw = run(repo, "format-patch", "-1", "--stdout")
    notes = parse_email(raw)
    assert notes.commit == "Return four\n\nThe caller expects four."
    assert parse_email(b"diff --git a/x b/x\n") is None


def test_load_prefers_matching_report_and_warns_about_others(tmp_path):
    patch = tmp_path / "core.patch"
    patch.write_bytes(b"diff --git a/x b/x\n")
    assert load(patch, patch.read_bytes(), patch.name) is None
    (tmp_path / REPORT_NAME).write_bytes(html(REPORT))
    assert load(patch, patch.read_bytes(), patch.name).title == "Fix the parser"
    other = tmp_path / "other.patch"
    other.write_bytes(b"diff --git a/x b/x\n")
    notes = load(other, other.read_bytes(), other.name)
    assert not notes.title
    assert "different patch" in notes.warnings[0]

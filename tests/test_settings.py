"""The Settings window explains itself without descriptions."""

import pytest
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton
from test_ui import make_window, ready

from patch2repo import dialogs
from patch2repo.desktop import Editor
from patch2repo.dialogs import SettingsDialog


@pytest.fixture
def window(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    return window


def settings(qtbot, window, page="General") -> SettingsDialog:
    dialog = SettingsDialog(window, page)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def test_no_descriptions(qtbot, window):
    dialog = settings(qtbot, window)
    labels = [label.text() for label in dialog.findChildren(QLabel) if label.text()]
    assert not any("git version" in text for text in labels)
    # headings and field names only
    assert all(len(text) < 50 for text in labels)
    assert max(len(box.text()) for box in dialog.options.values()) > 30
    for key, words in (
        ("commit_after_apply", "Commit right after applying the patch"),
        ("push_after_commit", "Push right after the commit"),
    ):
        assert dialog.options[key].text() == words
    buttons = [button.text().strip() for button in dialog.findChildren(QPushButton)]
    assert not any("Forget" in text for text in buttons)
    assert {"Remove", "Remove missing folders", "Open folder"} <= set(buttons)


def test_saved_repositories(qtbot, tmp_path, window, repo):
    gone = tmp_path / "gone"
    gone.mkdir()
    window.store.remember(gone)
    gone.rmdir()
    dialog = settings(qtbot, window, "Repositories")
    heading = dialog.repo_heading.findChild(QLabel, "cardTitle")
    assert heading.text() == "Saved repositories: 2"
    assert not dialog.remove_repo.isEnabled()
    dialog.remove_missing.click()
    assert heading.text() == "Saved repositories: 1"
    assert not dialog.remove_missing.isEnabled()
    dialog.repo_list.topLevelItem(0).setSelected(True)
    dialog.remove_repo.click()
    assert heading.text() == "Saved repositories: 0"
    assert repo.is_dir()


def test_the_program_of_the_editor_is_in_its_field(qtbot, tmp_path, window, monkeypatch):
    found = str(tmp_path / "notepad++.exe")
    chosen = tmp_path / "mine.exe"
    chosen.write_text("")
    real = dialogs.resolve_editor

    def resolve(preset, custom="", paths=None):
        if preset == "custom":
            return real(preset, custom, paths)
        return Editor("notepadpp", "Notepad++", found, ("{file}",))

    monkeypatch.setattr(dialogs, "resolve_editor", resolve)
    dialog = settings(qtbot, window)
    assert dialog.editor.currentData() == "auto"
    assert dialog.editor_path.text() == found
    assert dialog.editor_path.isReadOnly()
    assert not dialog.editor_browse.isVisible()
    dialog.editor.setCurrentIndex(dialog.editor.findData("notepadpp"))
    assert dialog.editor_path.text() == found
    assert not dialog.editor_path.isReadOnly()
    # a program that was found is not a choice, so it is looked up again next time
    assert dialog.values()["editor_paths"] == {}
    dialog.editor_path.setText(str(chosen))
    assert dialog.values()["editor_paths"] == {"notepadpp": str(chosen)}
    assert not dialog.editor_problem.isVisible()
    dialog.editor_path.setText(str(tmp_path / "missing.exe"))
    assert dialog.editor_problem.text() == "This file does not exist."
    assert dialog.editor_problem.isVisible()
    dialog.editor_path.clear()
    dialog.editor_path.editingFinished.emit()
    assert dialog.editor_path.text() == found
    assert dialog.values()["editor_paths"] == {}
    dialog.editor.setCurrentIndex(dialog.editor.findData("custom"))
    assert dialog.editor_command.isVisible()
    assert not dialog.editor_path.isVisible()
    dialog.editor_command.setText("run.bat {file}")
    assert "batch file" in dialog.editor_problem.text()


@pytest.mark.parametrize(("state", "messages"), [("installed", 1), ("broken", 1), ("absent", 0)])
def test_the_menu_switches_say_when_they_work(qtbot, window, monkeypatch, state, messages):
    monkeypatch.setattr(window, "integration_state", lambda: (state, "The program is missing."))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: shown.append(args[2]))
    dialog = settings(qtbot, window, "System")
    for box in dialog.menu_kinds.values():
        box.setEnabled(True)
        box.click()
    assert len(shown) == messages
    assert all("saving" in text for text in shown)
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert ("The program is missing." in texts) is (state == "broken")
    assert dialog.install.text().strip() == ("Install" if state == "absent" else "Repair")

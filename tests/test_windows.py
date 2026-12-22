import os
import uuid

import pytest

from patch2repo import integration

pytestmark = pytest.mark.skipif(os.name != "nt", reason="native Windows boundary")


def _cleanup(base: str):
    import winreg

    def delete(path):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            ) as key:
                children = []
                index = 0
                while True:
                    try:
                        children.append(winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
        except FileNotFoundError:
            return
        for child in children:
            delete(path + "\\" + child)
        winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, path, winreg.KEY_WOW64_64KEY, 0)

    delete(base)


def _command(key_path: str) -> str:
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        key_path + r"\command",
        0,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as key:
        value, _ = winreg.QueryValueEx(key, "")
        return value


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    base = rf"Software\Patch2RepoTests\{uuid.uuid4().hex}"
    monkeypatch.setattr(integration, "CLASSES", base)
    monkeypatch.setattr(integration, "_programs_folder", lambda: tmp_path / "start-menu")
    yield base
    _cleanup(base)


def test_registry_install_change_and_remove_use_isolated_owned_keys(tmp_path, isolated):
    import winreg

    legacy = integration.legacy_verbs()[0]
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        legacy.key + r"\command",
        0,
        winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY,
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, 'old.exe -- "%1"')
    installed = integration.install_menu(tmp_path, ("files", "folders"))
    target = installed.target
    patch_key = integration.verbs("files")[0].key
    background = integration.verbs("folders")[1].key
    assert _command(patch_key).endswith(' -- "%1"')
    assert str(target) in _command(patch_key)
    assert _command(background).endswith(' -- "%V"')
    assert integration.installed_kinds() == ("files", "folders")
    with pytest.raises(FileNotFoundError):
        _command(legacy.key)
    with pytest.raises(FileNotFoundError):
        _command(integration.verbs("archives")[0].key)
    assert integration.update_menu(tmp_path, ("archives",)) is None
    assert integration.installed_kinds() == ("archives",)
    assert str(target) in _command(integration.verbs("archives")[0].key)
    integration.uninstall_menu()
    assert integration.installed_kinds() == ()
    with pytest.raises(FileNotFoundError):
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, patch_key)
    assert target.is_dir()


def test_windows_quote_roundtrip():
    import ctypes
    from ctypes import wintypes

    argv = [r"C:\Program Files\Python\pythonw.exe", r"C:\Tools & patches\launch.pyw"]
    command = integration.launch_command(argv).replace('"%1"', '"F:\\My patches\\café.patch"')
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    size = ctypes.c_int()
    pointer = parse(command, ctypes.byref(size))
    try:
        assert [pointer[i] for i in range(size.value)] == argv + [
            "--",
            "F:\\My patches\\café.patch",
        ]
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(pointer)

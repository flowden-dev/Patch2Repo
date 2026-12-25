"""Opens a file at a line in a Visual Studio that is already running.

devenv.exe ignores a line number while Visual Studio runs, so this asks the running
instance directly. It registers itself in the running object table of Windows, where any
program of the same user can reach its automation interface."""

from __future__ import annotations

import ctypes
import logging
import re
import sys
import time
from pathlib import Path, PureWindowsPath

ENTRY = re.compile(r"^!VisualStudio\.DTE\.\d+\.\d+:(\d+)$")
TEXT_VIEW = "{7651A703-06E5-11D1-8EBD-00A0C90F26EA}"
METHOD, GET = 1, 2
VT_EMPTY, VT_I4, VT_BSTR, VT_DISPATCH, VT_BOOL = 0, 3, 8, 9, 11
# Visual Studio answers this while a dialog is open or a solution loads
BUSY = (0x80010001, 0x8001010A)
PATIENCE = 4.0

_function = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)


class ComError(OSError):
    def __init__(self, result: int, what: str):
        super().__init__(f"{what} failed with 0x{result & 0xFFFFFFFF:08x}")
        self.result = result & 0xFFFFFFFF


class Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


class Value(ctypes.Union):
    _fields_ = [
        ("number", ctypes.c_int32),
        ("flag", ctypes.c_int16),
        ("pointer", ctypes.c_void_p),
        ("space", ctypes.c_void_p * 2),
    ]


class Variant(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 3),
        ("value", Value),
    ]


class Parameters(ctypes.Structure):
    _fields_ = [
        ("values", ctypes.POINTER(Variant)),
        ("names", ctypes.c_void_p),
        ("count", ctypes.c_uint32),
        ("named", ctypes.c_uint32),
    ]


IDISPATCH = Guid.from_buffer_copy(bytes.fromhex("0004020000000000c000000000000046"))
NOTHING = Guid()


class Windows:
    """The few system functions this module needs."""

    def __init__(self):
        ole, automation, user = (ctypes.WinDLL(name) for name in ("ole32", "oleaut32", "user32"))
        pointer, reference = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        self.start = self._declare(ole.CoInitializeEx, ctypes.c_int32, pointer, ctypes.c_uint32)
        self.stop = self._declare(ole.CoUninitialize, None)
        self.table = self._declare(
            ole.GetRunningObjectTable, ctypes.c_int32, ctypes.c_uint32, reference
        )
        self.context = self._declare(ole.CreateBindCtx, ctypes.c_int32, ctypes.c_uint32, reference)
        self.free = self._declare(ole.CoTaskMemFree, None, pointer)
        self.new_text = self._declare(automation.SysAllocString, pointer, ctypes.c_wchar_p)
        self.free_text = self._declare(automation.SysFreeString, None, pointer)
        self.minimized = self._declare(user.IsIconic, ctypes.c_int32, pointer)
        self.show = self._declare(user.ShowWindow, ctypes.c_int32, pointer, ctypes.c_int32)
        self.raise_window = self._declare(user.SetForegroundWindow, ctypes.c_int32, pointer)

    @staticmethod
    def _declare(function, result, *arguments):
        function.restype, function.argtypes = result, arguments
        return function


def _invoke(pointer: int, slot: int, types: tuple, *arguments, result=ctypes.c_int32) -> int:
    """Call one function of a COM object by its position in the object's table."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value
    address = ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))[slot]
    return _function(result, ctypes.c_void_p, *types)(address)(pointer, *arguments)


def _release(pointer: int | None) -> None:
    if pointer:
        _invoke(pointer, 2, (), result=ctypes.c_uint32)


class Automation:
    """An object of the automation interface. Properties and methods are called by name."""

    def __init__(self, api, pointer: int, deadline: float):
        self.api, self.pointer, self.deadline = api, pointer, deadline

    def __enter__(self):
        return self

    def __exit__(self, *_):
        _release(self.pointer)
        self.pointer = 0

    def _patient(self, what: str, call) -> None:
        while True:
            result = call() & 0xFFFFFFFF
            if result in BUSY and time.monotonic() < self.deadline:
                time.sleep(0.1)
                continue
            if result & 0x80000000:
                raise ComError(result, what)
            return

    def _run(self, name: str, how: int, arguments: tuple):
        text = (ctypes.c_wchar_p * 1)(name)
        number = ctypes.c_int32()
        by_name = (
            ctypes.POINTER(Guid),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_int32),
        )
        self._patient(
            name,
            lambda: _invoke(self.pointer, 5, by_name, NOTHING, text, 1, 0, ctypes.byref(number)),
        )
        values = (Variant * max(1, len(arguments)))()
        texts = []
        # the interface expects the arguments from the last to the first
        for value, argument in zip(values, reversed(arguments), strict=False):
            if isinstance(argument, bool):
                value.kind, value.value.flag = VT_BOOL, -1 if argument else 0
            elif isinstance(argument, int):
                value.kind, value.value.number = VT_I4, argument
            else:
                texts.append(self.api.new_text(argument))
                value.kind, value.value.pointer = VT_BSTR, texts[-1]
        parameters = Parameters(values, None, len(arguments), 0)
        result = Variant()
        types = (
            ctypes.c_int32,
            ctypes.POINTER(Guid),
            ctypes.c_uint32,
            ctypes.c_uint16,
            ctypes.POINTER(Parameters),
            ctypes.POINTER(Variant),
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        try:
            self._patient(
                name,
                lambda: _invoke(
                    self.pointer,
                    6,
                    types,
                    number.value,
                    NOTHING,
                    0,
                    how,
                    ctypes.byref(parameters),
                    ctypes.byref(result),
                    None,
                    None,
                ),
            )
        finally:
            for text_pointer in texts:
                self.api.free_text(text_pointer)
        return self._result(result)

    def _result(self, result: Variant):
        if result.kind == VT_DISPATCH and result.value.pointer:
            return Automation(self.api, result.value.pointer, self.deadline)
        if result.kind == VT_BSTR:
            pointer = result.value.pointer
            text = ctypes.wstring_at(pointer) if pointer else ""
            self.api.free_text(pointer)
            return text
        if result.kind == VT_I4:
            return result.value.number
        if result.kind == VT_BOOL:
            return bool(result.value.flag)
        return None

    def get(self, name: str):
        return self._run(name, GET, ())

    def call(self, name: str, *arguments):
        return self._run(name, METHOD, arguments)


def _check(result: int, what: str) -> None:
    if result & 0x80000000:
        raise ComError(result, what)


def _running(api, deadline: float) -> list[Automation]:
    """Every Visual Studio of this user that is running."""
    pointer = ctypes.c_void_p
    reference = ctypes.POINTER(pointer)
    table, context, listing = pointer(), pointer(), pointer()
    found = []
    try:
        _check(api.table(0, ctypes.byref(table)), "Running object table")
        _check(api.context(0, ctypes.byref(context)), "Bind context")
        _check(
            _invoke(table.value, 9, (reference,), ctypes.byref(listing)), "Running object listing"
        )
        while True:
            entry, count = pointer(), ctypes.c_uint32()
            step = (ctypes.c_uint32, reference, ctypes.POINTER(ctypes.c_uint32))
            result = _invoke(listing.value, 3, step, 1, ctypes.byref(entry), ctypes.byref(count))
            if result or not entry.value:
                return found
            unknown, name = pointer(), pointer()
            try:
                shown = (pointer, pointer, reference)
                if _invoke(entry.value, 20, shown, context.value, None, ctypes.byref(name)):
                    continue
                text = ctypes.wstring_at(name.value)
                api.free(name.value)
                if not ENTRY.match(text):
                    continue
                get = (pointer, reference)
                if _invoke(table.value, 6, get, entry.value, ctypes.byref(unknown)):
                    continue
                dispatch = pointer()
                query = (ctypes.POINTER(Guid), reference)
                if not _invoke(unknown.value, 0, query, IDISPATCH, ctypes.byref(dispatch)):
                    found.append(Automation(api, dispatch.value, deadline))
            finally:
                _release(unknown.value)
                _release(entry.value)
    finally:
        for value in (listing, context, table):
            _release(value.value)


def _parts(path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in PureWindowsPath(str(path)).parts)


def _closeness(solution: str, file, root) -> int:
    """How well an open solution matches the file: in the same repository, then nearby."""
    if not solution:
        return 0
    home, target = _parts(solution)[:-1], _parts(file)
    shared = 0
    for a, b in zip(home, target, strict=False):
        if a != b:
            break
        shared += 1
    base = _parts(root) if root else ()
    inside = bool(base) and home[: len(base)] == base
    return (1000 if inside else 0) + (500 if shared == len(home) else 0) + shared


def _solution(studio: Automation) -> str:
    try:
        with studio.get("Solution") as solution:
            return solution.get("FullName") or ""
    except (ComError, AttributeError, TypeError):
        return ""


def _open(api, studio: Automation, file, line: int) -> str:
    with studio.get("ItemOperations") as operations:
        window = operations.call("OpenFile", str(file), TEXT_VIEW)
    reached = "file"
    try:
        with window, window.get("Document") as document, document.get("Selection") as selection:
            selection.call("GotoLine", line, False)
            reached = "line"
            with selection.get("ActivePoint") as point:
                # 0 puts the line in the middle of the window
                point.call("TryToShow", 0)
    except (ComError, AttributeError, TypeError) as exc:
        logging.getLogger("patch2repo").info("Visual Studio line: %s", exc)
    try:
        with studio.get("MainWindow") as main:
            main.call("Activate")
            handle = main.get("HWnd")
        if handle:
            if api.minimized(handle):
                api.show(handle, 9)
            api.raise_window(handle)
    except (ComError, AttributeError, TypeError) as exc:
        logging.getLogger("patch2repo").info("Visual Studio window: %s", exc)
    return reached


def open_at(file: Path, line: int, root: Path | None = None, api=None) -> str:
    """Open a file in a running Visual Studio, in the one with the matching solution first.

    Returns "line" or "file" for what was reached, or an empty string if none is running."""
    if api is None:
        if sys.platform != "win32":
            return ""
        api = Windows()
    started = api.start(None, 0)
    studios: list[Automation] = []
    try:
        studios = _running(api, time.monotonic() + PATIENCE)
        ranked = sorted(studios, key=lambda s: -_closeness(_solution(s), file, root))
        for studio in ranked:
            try:
                return _open(api, studio, file, max(1, line))
            except (ComError, AttributeError, TypeError) as exc:
                logging.getLogger("patch2repo").info("Visual Studio: %s", exc)
        return ""
    except ComError as exc:
        logging.getLogger("patch2repo").info("Visual Studio: %s", exc)
        return ""
    finally:
        for studio in studios:
            _release(studio.pointer)
            studio.pointer = 0
        if started >= 0:
            api.stop()

"""The automation client against a stand-in for COM with real function tables in memory."""

import ctypes
from pathlib import Path, PureWindowsPath

import pytest

from patch2repo import desktop, visualstudio
from patch2repo.visualstudio import (
    BUSY,
    IDISPATCH,
    VT_BSTR,
    VT_DISPATCH,
    VT_I4,
    Guid,
    Parameters,
    Variant,
    open_at,
)

NOT_FOUND = -0x7FFDFFFA
pointer, i32, u32 = ctypes.c_void_p, ctypes.c_int32, ctypes.c_uint32
reference = ctypes.POINTER(pointer)


class Fake:
    """A COM object: a pointer to a table of functions."""

    def __init__(self, world, slots):
        self.world, self.references = world, 1
        world.objects.append(self)
        basics = {
            0: (i32, (ctypes.POINTER(Guid), reference), self.query),
            1: (u32, (), self.add),
            2: (u32, (), self.release),
        }
        table = (pointer * 24)()
        self.keep = []
        for slot, (result, types, function) in {**basics, **slots}.items():
            made = ctypes.CFUNCTYPE(result, pointer, *types)(function)
            self.keep.append(made)
            table[slot] = ctypes.cast(made, pointer).value
        self.table = table
        self.body = pointer(ctypes.addressof(table))
        self.address = ctypes.addressof(self.body)

    def query(self, this, wanted, out):
        if bytes(wanted.contents.data) != bytes(IDISPATCH.data):
            return -0x7FFFBFFE
        self.references += 1
        out[0] = self.address
        return 0

    def add(self, this):
        self.references += 1
        return self.references

    def release(self, this):
        self.references -= 1
        assert self.references >= 0
        return self.references


class FakeDispatch(Fake):
    def __init__(self, world, name, members, busy=0):
        self.name, self.members, self.busy = name, members, busy
        super().__init__(
            world,
            {
                5: (i32, (ctypes.POINTER(Guid), pointer, u32, u32, ctypes.POINTER(i32)), self.ids),
                6: (
                    i32,
                    (
                        i32,
                        ctypes.POINTER(Guid),
                        u32,
                        ctypes.c_uint16,
                        ctypes.POINTER(Parameters),
                        ctypes.POINTER(Variant),
                        pointer,
                        pointer,
                    ),
                    self.invoke,
                ),
            },
        )

    def ids(self, this, iid, names, count, locale, out):
        if self.busy:
            self.busy -= 1
            return ctypes.c_int32(BUSY[self.busy % 2]).value
        name = ctypes.cast(names, ctypes.POINTER(ctypes.c_wchar_p))[0]
        if name not in self.members:
            return NOT_FOUND
        out[0] = list(self.members).index(name)
        return 0

    def invoke(self, this, number, iid, locale, how, parameters, result, error, argument):
        name = list(self.members)[number]
        given = []
        for i in reversed(range(parameters.contents.count)):
            value = parameters.contents.values[i]
            given.append(
                ctypes.wstring_at(value.value.pointer)
                if value.kind == VT_BSTR
                else value.value.number
                if value.kind == VT_I4
                else bool(value.value.flag)
            )
        answer = self.members[name]
        self.world.calls.append((self.name, name, how, *given))
        if callable(answer):
            answer = answer(*given)
        if isinstance(answer, FakeDispatch):
            answer.references += 1
            result.contents.kind, result.contents.value.pointer = VT_DISPATCH, answer.address
        elif isinstance(answer, str):
            result.contents.kind = VT_BSTR
            result.contents.value.pointer = self.world.new_text(answer)
        elif isinstance(answer, int):
            result.contents.kind, result.contents.value.number = VT_I4, answer
        return 0


class World:
    """Stands in for the system functions and the running object table."""

    def __init__(self):
        self.objects, self.calls, self.texts, self.entries = [], [], {}, []
        self.started = 0
        self.raised = []
        self.iconic = False

    def start(self, reserved, mode):
        self.started += 1
        return 0

    def stop(self):
        self.started -= 1

    def new_text(self, text):
        buffer = ctypes.create_unicode_buffer(text)
        address = ctypes.addressof(buffer)
        self.texts[address] = buffer
        return address

    def free_text(self, address):
        if address:
            del self.texts[address]

    free = free_text

    def minimized(self, handle):
        return self.iconic

    def show(self, handle, how):
        self.raised.append(("show", handle, how))

    def raise_window(self, handle):
        self.raised.append(("raise", handle))

    def context(self, reserved, out):
        out._obj.value = Fake(self, {}).address
        return 0

    def table(self, reserved, out):
        monikers = []
        for name, _ in self.entries:

            def display(this, context, left, text, name=name):
                text[0] = self.new_text(name)
                return 0

            monikers.append(Fake(self, {20: (i32, (pointer, pointer, reference), display)}))
        left = list(monikers)

        def following(this, count, entry, fetched):
            if not left:
                return 1
            entry[0] = left.pop(0).address
            fetched[0] = 1
            return 0

        listing = Fake(self, {3: (i32, (u32, reference, ctypes.POINTER(u32)), following)})

        def running(this, result):
            result[0] = listing.address
            return 0

        def object_of(this, moniker, result):
            index = next(i for i, m in enumerate(monikers) if m.address == moniker)
            target = self.entries[index][1]
            target.references += 1
            result[0] = target.address
            return 0

        table = Fake(
            self,
            {6: (i32, (pointer, reference), object_of), 9: (i32, (reference,), running)},
        )
        out._obj.value = table.address
        return 0

    def studio(self, number, solution, busy=0, broken=False):
        point = FakeDispatch(self, f"point{number}", {"TryToShow": lambda how: True})
        selection = FakeDispatch(
            self,
            f"selection{number}",
            {"ActivePoint": point} | ({} if broken else {"GotoLine": lambda *a: None}),
        )
        document = FakeDispatch(self, f"document{number}", {"Selection": selection})
        window = FakeDispatch(self, f"window{number}", {"Document": document})
        operations = FakeDispatch(self, f"operations{number}", {"OpenFile": lambda *a: window})
        main = FakeDispatch(self, f"main{number}", {"Activate": lambda: None, "HWnd": 77})
        opened = FakeDispatch(self, f"solution{number}", {"FullName": solution})
        studio = FakeDispatch(
            self,
            f"studio{number}",
            {"Solution": opened, "ItemOperations": operations, "MainWindow": main},
            busy,
        )
        self.entries.append((f"!VisualStudio.DTE.17.0:{number}", studio))
        return studio

    def balanced(self):
        """Every reference and text the client got was given back."""
        assert not self.texts
        assert self.started == 0
        alive = [o for o in self.objects if isinstance(o, FakeDispatch)]
        assert all(o.references == 1 for o in alive)
        assert all(o.references == 0 for o in self.objects if o not in alive)


FILE = PureWindowsPath("F:/Dev/Hub/src/hub.cpp")
ROOT = PureWindowsPath("F:/Dev/Hub")


def test_the_running_studio_opens_the_file_at_the_line():
    world = World()
    world.entries.append(("!{D1D2-something-else}", FakeDispatch(world, "other", {})))
    world.studio(1, "F:\\Dev\\Hub\\Hub.sln", busy=3)
    world.iconic = True
    assert open_at(FILE, 42, ROOT, world) == "line"
    calls = [call for call in world.calls if call[1] in ("OpenFile", "GotoLine", "Activate")]
    assert calls == [
        ("operations1", "OpenFile", 1, str(FILE), visualstudio.TEXT_VIEW),
        ("selection1", "GotoLine", 1, 42, False),
        ("main1", "Activate", 1),
    ]
    assert world.raised == [("show", 77, 9), ("raise", 77)]
    world.balanced()


def test_the_solution_of_the_repository_is_preferred():
    world = World()
    world.studio(1, "")
    world.studio(2, "F:\\Dev\\Other\\Other.sln")
    world.studio(3, "f:\\dev\\hub\\build\\Hub.sln")
    assert open_at(FILE, 1, ROOT, world) == "line"
    assert {call[0] for call in world.calls if call[1] == "OpenFile"} == {"operations3"}
    world.balanced()


def test_without_a_line_or_without_a_studio():
    world = World()
    world.studio(1, "", broken=True)
    assert open_at(FILE, 3, ROOT, world) == "file"
    world.balanced()
    nothing = World()
    assert open_at(FILE, 3, ROOT, nothing) == ""
    nothing.balanced()


def test_a_studio_that_stays_busy_is_skipped(monkeypatch):
    monkeypatch.setattr(visualstudio, "PATIENCE", 0.2)
    world = World()
    world.studio(1, "F:\\Dev\\Hub\\Hub.sln", busy=10_000)
    world.studio(2, "")
    assert open_at(FILE, 3, ROOT, world) == "line"
    assert {call[0] for call in world.calls if call[1] == "OpenFile"} == {"operations2"}
    world.balanced()


def test_layouts_match_the_windows_headers():
    wide = ctypes.sizeof(pointer) == 8
    assert ctypes.sizeof(Variant) == (24 if wide else 16)
    assert Variant.value.offset == 8
    assert ctypes.sizeof(Parameters) == (24 if wide else 16)
    assert ctypes.sizeof(Guid) == 16


@pytest.fixture
def started(monkeypatch):
    commands = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda command, **_: commands.append(command))
    return commands


def test_studio_starts_with_the_line_when_none_is_running(started, monkeypatch):
    editor = desktop.Editor(
        "visualstudio", "VS", "C:\\VS\\devenv.exe", desktop.ARGUMENTS["visualstudio"]
    )
    monkeypatch.setattr(visualstudio, "open_at", lambda *_: "")
    assert desktop.open_in_editor(editor, Path("a b.cpp"), 7, Path("."))
    assert started == [["C:\\VS\\devenv.exe", "/edit", "a b.cpp", "/command", "Edit.GoTo 7"]]
    monkeypatch.setattr(visualstudio, "open_at", lambda *_: "line")
    assert desktop.open_in_editor(editor, Path("a b.cpp"), 7, Path("."))
    assert len(started) == 1


@pytest.mark.parametrize(
    "command, expected",
    [
        ('"C:\\Tools\\Cursor.exe"', ["--goto", "x.py:5"]),
        ('"C:\\Sublime Text\\sublime_text.exe"', ["x.py:5"]),
        ("rider64.exe", ["--line", "5", "x.py"]),
        ("devenv.exe", ["/edit", "x.py", "/command", "Edit.GoTo 5"]),
        ("unknown.exe", ["x.py"]),
        ("Cursor.exe --wait", ["--wait", "x.py"]),
    ],
)
def test_a_custom_program_gets_the_line_if_its_syntax_is_known(command, expected):
    editor = desktop.resolve_editor("custom", command)
    assert editor.command(Path("x.py"), 5)[1:] == expected

import time

import pytest

from patch2repo.symbols import CodeFile, chain, clean_comment, family, is_keyword, outline

HEADER = """#pragma once

namespace net {

/// Keeps one connection open.
class Client final : public Base<int> {
public:
    explicit Client(const char* host);
    ~Client();

    /**
     * Sends bytes.
     * @param data what to send
     * @return the bytes that were sent
     */
    [[nodiscard]] int send(const std::vector<char>& data, int flags = 0) const noexcept;

    bool open = false;  // set by connect()
    static constexpr int LIMIT = 16;

private:
    enum class State { Idle, Busy };
    State state_ = State::Idle;
};

}  // namespace net

#define RETRIES 3
typedef unsigned long long Tick;
using Clock = Timer<Tick>;
"""

SOURCE = """#include "client.hpp"

int net::Client::send(const std::vector<char>& data, int flags) const noexcept {
    int total = 0;
    for (auto& part : data) {
        total += part;  // total in a comment
    }
    auto twice = [&](int value) { return value * total; };
    if (total > RETRIES) {
        return twice(total);
    }
    return total;
}

static const char* text = "class Fake { void nothing() {";
"""


def one(text, path, name):
    found = CodeFile(path, text).declarations(name)
    assert found, name
    return found[0]


@pytest.mark.parametrize(
    ("name", "kind", "line", "signature", "doc", "container"),
    [
        ("Client", "class", 6, "class Client final", "Keeps one connection open.", "net"),
        ("send", "function", 16, "int send(const std::vector<char>&", "Sends bytes.", "Client"),
        ("open", "field", 18, "bool open = false", "set by connect()", "Client"),
        ("LIMIT", "field", 19, "static constexpr int LIMIT = 16", "", "Client"),
        ("State", "enum", 22, "enum class State", "", "Client"),
        ("Busy", "value", 22, "Busy", "", "State"),
        ("RETRIES", "macro", 28, "#define RETRIES 3", "", ""),
        ("Tick", "alias", 29, "typedef unsigned long long Tick", "", ""),
        ("Clock", "alias", 30, "using Clock = Timer<Tick>", "", ""),
    ],
)
def test_cpp_header_declarations(name, kind, line, signature, doc, container):
    found = one(HEADER, "client.hpp", name)
    assert (found.kind, found.line, found.container) == (kind, line, container)
    assert signature in found.signature
    assert doc in found.doc


def test_locals_parameters_and_lambdas_stay_inside_their_block():
    file = CodeFile("client.cpp", SOURCE)
    total = one(SOURCE, "client.cpp", "total")
    assert (total.kind, total.line) == ("variable", 4)
    assert file.text[: total.local[1]].endswith("return total;\n}")
    flags = one(SOURCE, "client.cpp", "flags")
    assert flags.kind == "parameter"
    part = one(SOURCE, "client.cpp", "part")
    assert (part.kind, part.signature) == ("variable", "auto& part")
    assert one(SOURCE, "client.cpp", "value").signature == "int value"
    # comments and text are never references
    assert len(file.occurrences("total")) == SOURCE.count("total") - 1
    assert not CodeFile("client.cpp", SOURCE).declarations("Fake")


def test_scopes_and_the_bar_above_the_code():
    scopes = outline(SOURCE, "client.cpp")
    assert [s.name for s in chain(scopes, 10)] == ["net::Client::send"]
    assert chain(scopes, 14) == []
    inside = [s.short for s in chain(outline(HEADER, "client.hpp"), 18)]
    assert inside == ["net", "Client"]


def test_python_declarations():
    text = '''"""Module."""
from os import path as p

LIMIT: int = 3


class Store:
    """Keeps values.

    More text."""

    name = "x"

    def __init__(self, folder):
        self.folder = folder  # where it is

    @property
    def size(self) -> int:
        """How many."""
        return [n for n in range(3)][0]


def load(path, *rest, deep=False):
    # loads it
    with open(path) as stream:
        return stream.read()
'''
    assert one(text, "a.py", "Store").doc.startswith("Keeps values.")
    size = one(text, "a.py", "size")
    assert (size.kind, size.container, size.doc) == ("function", "Store", "How many.")
    folder = [d for d in CodeFile("a.py", text).declarations("folder") if not d.local]
    assert folder[0].kind == "field"
    assert folder[0].doc == "where it is"
    assert one(text, "a.py", "deep").kind == "parameter"
    assert one(text, "a.py", "stream").kind == "variable"
    assert one(text, "a.py", "LIMIT").signature == "LIMIT: int = 3"
    assert [s.name for s in chain(outline(text, "a.py"), 19)] == ["Store", "size"]


@pytest.mark.parametrize(
    ("path", "text", "name", "kind", "line"),
    [
        ("a.cs", "class A {\n    public string Name { get; set; }\n}\n", "Name", "function", 2),
        ("a.cs", "class A {\n    public event Action Done;\n}\n", "Done", "field", 2),
        ("a.java", "class A {\n    int run(int x) { return x; }\n}\n", "run", "function", 2),
        ("a.ts", "export const go = (a: number) => {\n  return a;\n};\n", "go", "function", 1),
        ("a.js", "class A {\n  run() {\n    return 1;\n  }\n}\n", "run", "function", 2),
        ("a.go", "func (s *Srv) Run(n int) error {\n\treturn nil\n}\n", "Run", "function", 1),
        ("a.rs", "pub fn run(n: u8) -> u8 {\n    n\n}\n", "run", "function", 1),
        ("a.au3", "Func _Run($a)\n    Local $b = 1\nEndFunc\n", "_Run", "function", 1),
        ("a.au3", "Func _Run($a)\n    Local $b = 1\nEndFunc\n", "$b", "variable", 2),
        ("a.asm", "start proc\n    mov eax, 1\nstart endp\n", "start", "function", 1),
        ("a.sql", "CREATE TABLE users (\n  id INT\n);\n", "users", "class", 1),
    ],
)
def test_other_languages(path, text, name, kind, line):
    found = one(text, path, name)
    assert (found.kind, found.line) == (kind, line)


def test_names_and_keywords_under_the_cursor():
    file = CodeFile("a.cpp", "int count = other->size();\n")
    assert file.word_at(1, 5)[0] == "count"
    assert file.word_at(1, 20)[0] == "size"
    assert file.word_at(1, 10)[0] == ""
    assert file.word_at(99, 0)[0] == ""
    assert is_keyword("return", "a.cpp")
    assert is_keyword("lambda", "a.py")
    assert not is_keyword("lambda", "a.cpp")
    assert family("notes.txt") == ""
    assert outline("anything {", "notes.txt") == ()


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("// plain", "plain"),
        ("/** Adds.\n * @param a first\n */", "Adds.\na: first"),
        ("/// <summary>Adds.</summary>", "Adds."),
        ("# -----\n# Title\n# -----", "Title"),
        ("; assembler", "assembler"),
    ],
)
def test_comment_markers_are_removed(raw, clean):
    assert clean_comment(raw) == clean


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "{" * 5000,
        "}" * 5000,
        "(" * 5000 + ")",
        "<" * 5000,
        "a::" * 3000,
        'R"(' + "x" * 5000,
        "/*" * 3000,
        '"' * 4999,
        "class " * 2000,
        "int a, " * 3000,
        "#define A \\\n" * 2000,
        "template<" * 1500 + ">" * 1500 + " class X {};",
    ],
)
@pytest.mark.parametrize("path", ["a.cpp", "a.cs", "a.js", "a.py", "a.au3", "a.asm", "a.sql"])
def test_broken_code_is_harmless_and_fast(path, text):
    started = time.monotonic()
    file = CodeFile(path, text)
    assert len(file.code) == len(file.masked) == len(text)
    assert file.masked.count("\n") == text.count("\n")
    for scope in file.scopes:
        assert 0 <= scope.start <= scope.end <= len(text)
    for name in ("a", "X", "class"):
        file.declarations(name)
    assert time.monotonic() - started < 5

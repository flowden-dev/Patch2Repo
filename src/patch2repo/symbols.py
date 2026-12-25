"""What a name in the code means: declarations, their comments and the function around a line.

Reads source files as text, without a compiler or build settings. That works in every
repository and on code that does not build yet, but it matches by name and context."""

from __future__ import annotations

import keyword
import re
from bisect import bisect_right
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from . import cancel

_C_SUFFIXES = (
    ".c .cc .cpp .cxx .c++ .ixx .cppm .mm .m .h .hh .hpp .hxx .inl .ipp .tpp .tcc .cs .java .js "
    ".jsx .ts .tsx .mjs .go .rs .kt .swift .hlsl .glsl .fx .shader .vert .frag .idl"
)
FAMILIES = {
    **dict.fromkeys(_C_SUFFIXES.split(), "c"),
    **dict.fromkeys(".py .pyw .pyi .pyx .pxd".split(), "python"),
    ".au3": "autoit",
    **dict.fromkeys(".asm .s .inc .nasm .masm".split(), "asm"),
    ".sql": "sql",
    **dict.fromkeys(".sh .ps1 .psm1 .cmake .bat .cmd .rb .pl".split(), "script"),
}
_NAMED = {"cmakelists.txt": "script", "makefile": "script", "dockerfile": "script"}
_TICKED = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".go")
_NESTING = (".js", ".jsx", ".ts", ".tsx", ".mjs")

_STRING = r'"(?:[^"\\\n]|\\.)*"'
_CHAR = r"\b(?:u8|[uUL])'(?:[^'\\\n]|\\.)+'|(?<!\w)'(?:[^'\\\n]|\\.)*'"
_RAW = r'\b(?:u8|[uUL])?R"(?P<d>[^()\\\s]{0,16})\(.*?\)(?P=d)"|\$?@\$?"(?:[^"]|"")*"|""".*?"""'
_C_COMMENT = r"//(?:[^\\\n]|\\.)*|/\*.*?(?:\*/|\Z)"
_TOKENS = {
    "c": rf"(?P<comment>{_C_COMMENT})|(?P<string>{_RAW}|\$?{_STRING}|{_CHAR})",
    "ticked": rf"(?P<comment>{_C_COMMENT})|(?P<string>`(?:[^`\\]|\\.)*`|{_STRING}|{_CHAR})",
    "python": r"(?P<comment>#[^\n]*)|(?P<string>(?:\b[rRbBuUfF]{1,3})?"
    r'(?:"""(?:[^\\]|\\.)*?(?:"""|\Z)|'
    r"'''(?:[^\\]|\\.)*?(?:'''|\Z)|"
    r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'))",
    "autoit": r"(?P<comment>;[^\n]*|(?im:^[ \t]*\#(?:cs|comments-start)\b)(?s:.*?)"
    r"(?:(?im:^[ \t]*\#(?:ce|comments-end)\b[^\n]*)|\Z))|(?P<string>\"[^\"\n]*\"|'[^'\n]*')",
    "asm": r"(?P<comment>;[^\n]*)|(?P<string>\"[^\"\n]*\"|'[^'\n]*')",
    "sql": r"(?P<comment>--[^\n]*|/\*.*?(?:\*/|\Z)|(?<![\w&])\#[^\n]*)"
    r"|(?P<string>'(?:[^'\\]|\\.|'')*')",
    "script": r"(?P<comment><\#.*?\#>|(?<![\w$\{&\\])\#[^\n]*|(?im:^[ \t]*(?:rem\b|::)[^\n]*))"
    r"|(?P<string>\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*')",
}
_TOKENS = {name: re.compile(pattern, re.DOTALL) for name, pattern in _TOKENS.items()}
_INTERPOLATED = re.compile(r"\{[^{}\n]*\}")

# words before a name that rule out a declaration
_NOT_TYPES = frozenset(
    "return else case goto new delete throw co_return co_await co_yield await yield typeof in of "
    "instanceof is as do and or not xor if while switch sizeof alignof using namespace operator "
    "default break continue out ref this super assert import from package include".split()
)
_CONTROL = frozenset(
    "if for while switch catch do else try return sizeof foreach using lock fixed checked "
    "unchecked synchronized when __try __except __finally finally with match loop unsafe "
    "constexpr select BOOST_FOREACH Q_FOREACH".split()
)
_AFTER_PARAMETERS = frozenset(
    "const noexcept override final volatile throw mutable requires where throws abstract sealed "
    "WINAPI CALLBACK".split()
)
_C_WORDS = (
    "if else for while do switch case default break continue return goto try catch throw class struct "
    "union enum namespace template typename using typedef public private protected virtual override "
    "static extern inline const constexpr volatile explicit friend operator new delete this nullptr "
    "null true false sizeof alignof alignas decltype noexcept static_assert static_cast dynamic_cast "
    "reinterpret_cast const_cast co_await co_yield co_return requires auto void bool char short int "
    "long float double signed unsigned wchar_t char8_t char16_t char32_t __int64 __try __except "
    "__finally __declspec __forceinline __stdcall __cdecl __fastcall __thiscall"
)
_KEYWORDS = {
    "c": frozenset(_C_WORDS.split()),
    "ticked": frozenset(
        "if else for while do switch case default break continue return try catch throw finally class "
        "enum new delete this null undefined true false typeof instanceof in of void var let const "
        "function async await yield import export from extends interface package func type go defer "
        "range struct map chan nil super static string number boolean any".split()
    ),
    ".cs": frozenset(
        "abstract as base byte checked decimal delegate event finally fixed foreach implicit in "
        "interface internal is lock object out params readonly ref sbyte sealed string uint ulong "
        "unchecked unsafe ushort var async await".split()
    ),
    "python": frozenset([*keyword.kwlist, "self", "cls"]),
    "autoit": frozenset(
        "func endfunc local global dim static const enum if then else elseif endif while wend for "
        "next to step in do until select endselect switch endswitch case return exitloop "
        "continueloop byref and or not true false default".split()
    ),
}


def is_keyword(name: str, path: str) -> bool:
    kind = family(path)
    if kind == "autoit":
        return name.lower() in _KEYWORDS["autoit"]
    suffix = PurePosixPath(path).suffix.casefold()
    if suffix in _TICKED:
        return name in _KEYWORDS["ticked"]
    return name in _KEYWORDS.get(kind, ()) or name in _KEYWORDS.get(suffix, ())


_ACCESS = re.compile(
    r"\b(?:public|private|protected|signals|Q_SIGNALS|__published)\b\s*(?:slots|Q_SLOTS)?\s*:(?!:)"
)
_ATTRIBUTES = re.compile(
    r"\[\[.*?\]\]|\b(?:__declspec|__attribute__|alignas|_Alignas)\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)",
    re.DOTALL,
)
_TYPE_WORDS = (
    r"class|struct|union|enum(?:\s+(?:class|struct))?|interface|namespace|record|trait|impl|mod|"
    r"protocol|extension|object"
)
_TYPE = re.compile(
    rf"^\s*(?P<lead>(?:[\w.]+\s+)*?)(?P<word>{_TYPE_WORDS})\b(?P<rest>.*)$", re.DOTALL
)
_OPERATOR = re.compile(r"operator\s*(?:\(\s*\)|\[\s*\]|[^\s\w(]+|\s\w[\w:\s*&]*?)\s*(?=\()")
_EVENT = re.compile(
    r"^[ \t]*#[ \t]*(?P<directive>\w+)(?:[^\\\n]|\\(?:\n|.))*|[{}();]", re.MULTILINE
)

_DIRECTIVE = re.compile(r"^[ \t]*#(?:[^\\\n]|\\(?:\n|.))*", re.MULTILINE)

MAX_OCCURRENCES = 5000
MAX_HEADER = 4000
MAX_SIGNATURE = 12
MAX_DOC = 900


@dataclass(frozen=True)
class Scope:
    """A type, namespace or function with the lines it covers."""

    kind: str
    name: str
    label: str
    at: int
    start: int
    body: int
    end: int
    line: int = 0
    last: int = 0

    @property
    def short(self) -> str:
        return self.name.rsplit("::", 1)[-1].rsplit(".", 1)[-1]

    @property
    def owner(self) -> str:
        """The class in a name such as Hub::record."""
        parts = self.name.split("::")
        return parts[-2] if len(parts) > 1 else ""


@dataclass(frozen=True)
class Declaration:
    name: str
    kind: str
    path: str
    line: int
    signature: str
    doc: str = ""
    container: str = ""
    definition: bool = False
    weak: bool = False
    at: int = 0
    # the part of the file where a local name is valid
    local: tuple[int, int] | None = None
    removed: bool = False
    changed: bool = False


def family(path: str) -> str:
    """The way a file is read, or an empty string for files without code."""
    name = PurePosixPath(path).name.casefold()
    return _NAMED.get(name) or FAMILIES.get(PurePosixPath(name).suffix, "")


def _blank(text: str) -> str:
    if "\n" not in text:
        return " " * len(text)
    return "\n".join(" " * len(line) for line in text.split("\n"))


def _closing(text: str, start: int, pair: str = "()") -> int:
    """The index of the bracket that closes the one at start, or -1."""
    depth = 0
    for match in re.compile(f"[{re.escape(pair)}]").finditer(text, start):
        depth += 1 if match[0] == pair[0] else -1
        if not depth:
            return match.start()
    return -1


def _collapse(text: str) -> str:
    text = " ".join(text.split())
    return re.sub(r"\(\s+", "(", re.sub(r",?\s+([,);])|,(?=\))", r"\1", text))


class CodeFile:
    """One source file, read once: text without comments, scopes and declarations by name."""

    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text
        self.family = family(path)
        self.suffix = PurePosixPath(path).suffix.casefold()
        self.starts = [0, *(m.end() for m in re.finditer("\n", text))]
        self.code, self.masked = self._mask()
        self._scopes: tuple[Scope, ...] | None = None

    # positions

    def line_of(self, offset: int) -> int:
        return bisect_right(self.starts, offset)

    def offset(self, line: int, column: int = 0) -> int:
        line = max(1, min(line, len(self.starts)))
        return min(self.starts[line - 1] + column, len(self.text))

    def line_text(self, line: int) -> str:
        begin = self.offset(line)
        end = self.text.find("\n", begin)
        return self.text[begin : end if end >= 0 else len(self.text)]

    def _line_start(self, offset: int) -> int:
        return self.starts[self.line_of(offset) - 1]

    # reading

    def _mask(self) -> tuple[str, str]:
        """The text without comments, and without comments and strings. Same length and lines."""
        pattern = _TOKENS.get("ticked" if self.suffix in _TICKED else self.family)
        if pattern is None:
            return self.text, self.text
        code, masked, last = [], [], 0
        for match in pattern.finditer(self.text):
            before = self.text[last : match.start()]
            code.append(before)
            masked.append(before)
            token = match[0]
            if match["comment"] is not None:
                blank = _blank(token)
                code.append(blank)
                masked.append(blank)
            else:
                code.append(token)
                masked.append(self._mask_string(token))
            last = match.end()
        code.append(self.text[last:])
        masked.append(self.text[last:])
        return "".join(code), "".join(masked)

    def _mask_string(self, token: str) -> str:
        quote = token.lstrip("rRbBuUfFL8$@")[:1]
        head = token[: token.find(quote)] if quote else ""
        if len(token) < 2:
            return token
        inner = _blank(token[1:-1])
        if (
            (self.family == "python" and "f" in head.lower())
            or token.startswith("$")
            or quote == "`"
        ):
            # code inside an interpolated string is still code
            chars = list(inner)
            for match in _INTERPOLATED.finditer(token, 1, len(token) - 1):
                chars[match.start() - 1 : match.end() - 1] = match[0]
            inner = "".join(chars)
        # the end of a long string must not look like code at the start of a line
        last = "\n" if token.endswith("\n") else " " if "\n" in token else '"'
        return f'"{inner}{last}'

    @property
    def scopes(self) -> tuple[Scope, ...]:
        if self._scopes is None:
            reader = {
                "c": self._c_scopes,
                "python": self._python_scopes,
                "autoit": self._autoit_scopes,
                "asm": self._asm_scopes,
            }.get(self.family)
            # code that ends in the middle of a header still needs a valid range
            found = [replace(s, end=max(s.end, s.body)) for s in (reader() if reader else [])]
            self._scopes = tuple(
                replace(s, line=self.line_of(s.start), last=self.line_of(max(s.start, s.end - 1)))
                for s in sorted(found, key=lambda s: (s.start, -s.end))
            )
        return self._scopes

    def around(self, offset: int, header: bool = True) -> list[Scope]:
        """Scopes that contain an offset, from the outside in."""
        return [s for s in self.scopes if (s.start if header else s.body) <= offset < s.end]

    # C, C++, C#, Java, JavaScript and other languages with braces

    def _c_scopes(self) -> list[Scope]:
        text = self.masked
        scopes: list[Scope] = []
        # frame: container kind, scope index, boundary and parenthesis depth to go back to
        stack: list[tuple[str, int, int, int]] = []
        branches: list[tuple[list, int]] = []
        boundary = depth = 0

        def close(frames, position):
            for frame in frames:
                if frame[1] >= 0 and scopes[frame[1]].end < 0:
                    scopes[frame[1]] = replace(scopes[frame[1]], end=position)

        for match in _EVENT.finditer(text):
            position = match.start()
            directive = match["directive"]
            if directive:
                if directive in ("if", "ifdef", "ifndef"):
                    branches.append((list(stack), depth))
                elif directive.startswith("el") and branches:
                    # both branches may open the same block, so the second starts from the same place
                    kept, depth = branches[-1]
                    close([f for f in stack if f not in kept], position)
                    stack = list(kept)
                elif directive == "endif" and branches:
                    branches.pop()
                if not depth and not text[boundary:position].strip():
                    boundary = match.end()
                continue
            char = match[0]
            if char == "(":
                depth += 1
            elif char == ")":
                depth = max(0, depth - 1)
            elif char == ";":
                if not depth:
                    boundary = match.end()
            elif char == "{":
                parent = stack[-1][0] if stack else "file"
                kind, scope = (
                    ("init", None) if depth else self._c_header(boundary, position, parent)
                )
                index = -1
                if scope is not None:
                    index = len(scopes)
                    scopes.append(scope)
                if kind == "init" and depth:
                    # a lambda or an initializer inside parentheses
                    kind = "expression"
                stack.append((kind, index, boundary, depth))
                boundary, depth = match.end(), 0
            elif stack:
                kind, index, saved, depth = stack.pop()
                boundary = saved if kind in ("init", "expression") else match.end()
                if index >= 0:
                    scopes[index] = replace(scopes[index], end=match.end())
        close(stack, len(text))
        return scopes

    def _c_header(self, begin: int, brace: int, parent: str) -> tuple[str, Scope | None]:
        """What the block at brace belongs to: its kind and its scope if it has a name."""
        if brace - begin > MAX_HEADER:
            # a long table of macros in front of the real header
            begin = self.masked.find("\n", brace - MAX_HEADER, brace) + 1 or brace - MAX_HEADER
        head = _DIRECTIVE.sub(lambda m: _blank(m[0]), self.masked[begin:brace])
        access = [m.end() for m in _ACCESS.finditer(head)] if parent == "class" else []
        if access:
            begin += access[-1]
            head = head[access[-1] :]
        head = _ATTRIBUTES.sub(lambda m: _blank(m[0]), head)
        if self.suffix in (".cs", ".rs"):
            head = re.sub(r"^(?:\s*#?\[[^\]]*\])+", lambda m: _blank(m[0]), head)
        while found := re.match(r"\s*template\s*<", head):
            end = self._angle_end(head, found.end() - 1)
            if end < 0:
                break
            head = " " * end + head[end:]
        while macro := re.match(r"\s*[A-Za-z_]\w*\s*\(", head):
            # a macro on its own line, such as IMPLEMENT_DYNAMIC(Hub, Base), without a semicolon
            end = _closing(head, macro.end() - 1) + 1
            rest = re.match(r"[ \t]*\n\s*([A-Za-z_]\w*)", head[end:]) if end else None
            if not rest or rest[1] in _AFTER_PARAMETERS or rest[1] in _CONTROL:
                break
            head = _blank(head[:end]) + head[end:]
        begin_text = brace - len(head.lstrip())
        if not head.strip():
            return "block", None
        inside = parent in ("function", "block", "expression")
        nests = self.suffix in _NESTING
        if re.fullmatch(r"\s*(?:export\s+)?extern\s*\"\s*\"\s*", head):
            return ("block" if inside else "namespace"), None
        paren = self._first_paren(head)
        kind = self._c_type(head, paren)
        if kind:
            word, name, at = kind
            container = "namespace" if word in ("namespace", "mod") else "class"
            kind = "enum" if word.startswith("enum") else container
            label = name or ("(anonymous)" if container == "namespace" else word)
            return container if kind != "enum" else "enum", Scope(
                kind, name, label, begin + at, begin_text, brace, -1
            )
        if (nests or self.suffix == ".go") and (found := self._script_function(head)):
            name, at = found
            if self.suffix == ".go":
                begin_text = begin + head.rfind("func", 0, at)
            return "function", Scope("function", name, name, begin + at, begin_text, brace, -1)
        if paren < 0:
            if self.suffix == ".cs" and parent == "class" and not re.search(r"=\s*$", head):
                found = re.search(r"[\w>\]?]\s+(\w+)\s*$", head)
                if found and found[1] not in ("get", "set", "init", "add", "remove"):
                    scope = Scope(
                        "function",
                        found[1],
                        found[1],
                        begin + found.start(1),
                        begin_text,
                        brace,
                        -1,
                    )
                    return "function", scope
            last = head.rstrip()[-1:]
            word = re.search(r"(\w+)\s*$", head)
            if inside or (word and word[1] in _CONTROL):
                return ("init" if last in "=," or (last.isalnum() and not word) else "block"), None
            return "init", None
        if inside and not nests:
            return "block", None
        named = self._c_function(head, paren)
        if named is None:
            return "block", None
        name, at, label = named
        if name == "":
            return "init", None
        return "function", Scope("function", name, label, begin + at, begin_text, brace, -1)

    @staticmethod
    def _angle_end(text: str, start: int) -> int:
        depth = 0
        for i in range(start, len(text)):
            char = text[i]
            if char == "<":
                depth += 1
            elif char == ">" and text[i - 1] not in "-=":
                depth -= 1
                if not depth:
                    return i + 1
            elif char in ";{}":
                return -1
        return -1

    @staticmethod
    def _without_templates(text: str) -> str:
        operator = _OPERATOR.search(text)
        guard = operator.span() if operator else (0, 0)
        for _ in range(6):
            shorter = re.sub(
                r"(?<=[\w\s])<[^<>;{}]*>",
                lambda m: m[0] if guard[0] <= m.start() < guard[1] else _blank(m[0]),
                text,
            )
            if shorter == text:
                break
            text = shorter
        return text

    def _first_paren(self, head: str) -> int:
        """The parenthesis that opens the parameters of a function header."""
        plain = self._without_templates(head)
        operator = _OPERATOR.search(plain)
        if operator:
            return plain.find("(", operator.end())
        start = plain.find("(")
        while start >= 0:
            end = _closing(plain, start)
            if end < 0:
                return start
            # a macro such as DECLARE(x) before the real header
            rest = re.match(r"\s*([A-Za-z_][\w:]*)[\s*&]+[\w:~]+\s*\(", plain[end + 1 :])
            if not rest or rest[1] in _AFTER_PARAMETERS:
                return start
            start = plain.find("(", end + 1)
        return -1

    def _c_type(self, head: str, paren: int) -> tuple[str, str, int] | None:
        found = _TYPE.match(head)
        if not found:
            return None
        colon = re.search(r"(?<!:):(?!:)", head)
        if 0 <= paren and not (colon and found.start("word") < colon.start() < paren):
            if found["word"] != "record":
                return None
        rest = found["rest"]
        cut = re.search(
            r"(?<!:):(?!:)|<|\(|\b(?:final|sealed|extends|implements|where|for)\b", rest
        )
        named = rest[: cut.start()] if cut else rest
        if "=" in named:
            return None
        names = list(re.finditer(r"[A-Za-z_][\w.]*(?:\s*::\s*[A-Za-z_]\w*)*", named))
        if not names:
            before = re.search(r"\btype\s+(\w+)\s+$", head[: found.start("word")])
            if before:
                return found["word"], before[1], before.start(1)
            return found["word"], "", found.start("word")
        text = re.sub(r"\s+", "", names[-1][0])
        at = found.start("rest") + names[-1].end() - len(re.split(r"::|\.", text)[-1])
        return found["word"], text, at

    @staticmethod
    def _script_function(head: str) -> tuple[str, int] | None:
        for pattern in (
            r"\bfunction\s*\*?\s*(\w+)\s*(?:<[^{}]*>)?\(",
            r"\bfunc\s+(?:\([^)]*\)\s*)?(\w+)\s*(?:\[[^\]]*\])?\(",
            r"([\w$]+)\s*(?::[^={}]+)?[=:]\s*(?:async\s+)?(?:function\b|(?:\([^{}]*\)|\w+)[^={}]*=>\s*$)",
        ):
            found = re.search(pattern, head)
            if found:
                return found[1], found.start(1)
        return None

    def _c_function(self, head: str, paren: int) -> tuple[str, int, str] | None:
        """(name, offset, label) of a function header. The name is empty for an initializer."""
        plain = self._without_templates(head)
        before = plain[:paren]
        operator = _OPERATOR.search(plain)
        named = re.search(r"((?:~?\w+\s*::\s*)*)(~?\w+)\s*$", before)
        if operator:
            name = _collapse(operator[0])
            owner = re.search(r"((?:\w+\s*::\s*)+)$", plain[: operator.start()])
            text = re.sub(r"\s+", "", owner[1]) + name if owner else name
            at = operator.start()
        elif named:
            name = named[2]
            if name in _CONTROL or name in _NOT_TYPES:
                return None
            if re.search(r"(?<![=!<>])=(?!=)", before[: named.start()]):
                return None
            text = re.sub(r"\s+", "", named[1]) + name
            at = named.start(2)
        else:
            return None
        end = _closing(plain, paren)
        if end < 0:
            return None
        rest = "" if self.suffix in _NESTING else plain[end + 1 :]
        if re.match(r"[^{]*?(?<!:):(?!:)", rest) and not re.match(r"\s*->", rest):
            # inside a constructor's initializer list a brace after a name belongs to that member
            if re.search(r"\w\s*$", rest):
                return "", 0, ""
        elif re.match(r"\s*=", rest):
            return "", 0, ""
        parameters = _collapse(head[paren : end + 1])
        return text, at, f"{text}{parameters}"

    # Python, AutoIt and assembler

    def _python_scopes(self) -> list[Scope]:
        scopes: list[Scope] = []
        stack: list[tuple[int, int]] = []
        depth, end = 0, 0
        for number, begin in enumerate(self.starts):
            stop = self.starts[number + 1] if number + 1 < len(self.starts) else len(self.masked)
            line = self.masked[begin:stop]
            stripped = line.strip()
            shown = self.code[begin:stop].rstrip()
            if not stripped:
                # the end of a long string still belongs to its function
                end = begin + len(shown) if shown else end
                continue
            if not depth:
                indent = len(line) - len(line.lstrip())
                while stack and indent <= stack[-1][0]:
                    _, index = stack.pop()
                    scopes[index] = replace(scopes[index], end=end)
                found = re.match(r"[ \t]*(?:async[ \t]+)?(def|class)[ \t]+(\w+)", line)
                if found:
                    body = self._python_body(begin + found.end())
                    parameters = _collapse(self.code[begin + found.end() : body]).rstrip(":")
                    kind = "class" if found[1] == "class" else "function"
                    label = found[2] + (parameters if kind == "function" else "")
                    stack.append((indent, len(scopes)))
                    scopes.append(
                        Scope(
                            kind, found[2], label, begin + found.start(2), begin + indent, body, -1
                        )
                    )
            depth += sum(line.count(c) for c in "([{") - sum(line.count(c) for c in ")]}")
            depth = max(0, depth)
            end = begin + len(shown)
        for _, index in stack:
            scopes[index] = replace(scopes[index], end=end)
        return scopes

    def _python_body(self, start: int) -> int:
        depth = 0
        for match in re.compile(r"[()\[\]{}:\n]").finditer(self.masked, start):
            if match[0] in "([{":
                depth += 1
            elif match[0] in ")]}":
                depth -= 1
            elif depth <= 0:
                return match.end()
        return len(self.masked)

    def _autoit_scopes(self) -> list[Scope]:
        found = []
        for match in re.finditer(
            r"(?im)^[ \t]*(?:volatile[ \t]+)?func[ \t]+(\w+)[ \t]*(\([^\n]*\))?", self.masked
        ):
            end = re.compile(r"(?im)^[ \t]*endfunc\b").search(self.masked, match.end())
            label = match[1] + _collapse(self.code[match.end(1) : match.end()])
            stop = end.end() if end else len(self.masked)
            found.append(
                Scope("function", match[1], label, match.start(1), match.start(), match.end(), stop)
            )
        return found

    def _asm_scopes(self) -> list[Scope]:
        found = []
        for match in re.finditer(r"(?im)^[ \t]*([\w@$?.]+)[ \t]+proc\b", self.masked):
            end = re.compile(rf"(?im)^[ \t]*{re.escape(match[1])}[ \t]+endp\b").search(
                self.masked, match.end()
            )
            stop = end.end() if end else len(self.masked)
            found.append(
                Scope(
                    "function",
                    match[1],
                    match[1],
                    match.start(1),
                    match.start(1),
                    match.end(),
                    stop,
                )
            )
        return found

    # names

    def pattern(self, name: str) -> re.Pattern:
        edge = r"\w$" if self.suffix in _NESTING or self.family == "autoit" else r"\w"
        flags = re.IGNORECASE if self.family in ("autoit", "sql", "asm") else 0
        return re.compile(rf"(?<![{edge}]){re.escape(name)}(?![{edge}])", flags)

    def occurrences(self, name: str) -> list[int]:
        return [m.start() for m in self.pattern(name).finditer(self.masked)]

    def word_at(self, line: int, column: int) -> tuple[str, int]:
        """The name at a position and its offset, or an empty name outside of code."""
        begin = self.offset(line)
        text = self.line_text(line)
        edge = r"\$?\w+" if self.suffix in _NESTING or self.family == "autoit" else r"\w+"
        for match in re.finditer(edge, text):
            if match.start() <= column <= match.end():
                name, offset = match[0], begin + match.start()
                if name.lstrip("$")[:1].isdigit():
                    return "", 0
                if self.masked[offset : offset + len(name)] != name:
                    return "", 0
                return name, offset
        return "", 0

    def declarations(self, name: str) -> list[Declaration]:
        """Every place in this file that declares a name, in file order."""
        reader = {
            "c": self._c_declaration,
            "python": self._python_declaration,
            "autoit": self._autoit_declaration,
            "asm": self._asm_declaration,
            "sql": self._sql_declaration,
            "script": self._script_declaration,
        }.get(self.family)
        if reader is None:
            return []
        found, seen = [], set()
        scoped = {s.at: s for s in self.scopes}
        for i, at in enumerate(self.occurrences(name)):
            if not i % 200:
                cancel.check()
            if i > MAX_OCCURRENCES:
                break
            scope = scoped.get(at)
            declaration = self._from_scope(name, scope) if scope else reader(name, at)
            if declaration is None:
                continue
            key = (declaration.kind, declaration.container, declaration.local, declaration.weak)
            if self.family in ("python", "autoit", "script") and not scope:
                # a second assignment is not a second declaration
                if key in seen:
                    continue
                seen.add(key)
            found.append(declaration)
        return found

    def _from_scope(self, name: str, scope: Scope) -> Declaration:
        outer = [s for s in self.around(scope.start) if s is not scope and s.start < scope.start]
        container = scope.owner or (outer[-1].short if outer else "")
        kind = scope.kind
        body = scope.body
        if self.family == "python":
            signature = self._trim(self.code[scope.start : body]).rstrip(":")
            doc = self._docstring(body) or self._doc_above(self.line_of(scope.start))
        else:
            text = self.code[scope.start : body]
            if self.suffix in (".cs", ".rs"):
                text = re.sub(r"^(?:\s*#?\[[^\]]*\]\s*)+", "", text)
            signature = self._trim(text)
            doc = self._doc_above(self.line_of(scope.start))
        return Declaration(
            name,
            kind,
            self.path,
            self.line_of(scope.at),
            signature,
            doc,
            container,
            definition=True,
            at=scope.at,
        )

    def _make(self, name, kind, at, begin, end, container="", local=None, **more) -> Declaration:
        line = self.line_of(at)
        doc = self._doc_beside(end) or self._doc_above(self.line_of(begin))
        signature = self._trim(self.code[begin:end])
        if kind in ("parameter", "type parameter"):
            # the comment above belongs to the function and may have a line for this parameter
            owner = self._doc_above(self.line_of(local[0] if local else begin))
            found = re.search(rf"(?m)^{re.escape(name)}:\s*(.+)$", owner)
            doc = self._doc_beside(end) if "\n" in self.code[max(0, begin - 80) : begin] else ""
            doc = found[1] if found else doc
        return Declaration(
            name, kind, self.path, line, signature, doc, container, at=at, local=local, **more
        )

    # declarations in languages with braces

    def _c_declaration(self, name: str, at: int) -> Declaration | None:
        text = self.masked
        end = at + len(name)
        line_start = self._line_start(at)
        directive = re.match(r"[ \t]*#[ \t]*(\w+)", text[line_start:at])
        if directive:
            if directive[1] != "define" or not re.fullmatch(
                r"[ \t]*#[ \t]*define[ \t]+", text[line_start:at]
            ):
                return None
            stop = re.compile(r"(?:[^\\\n]|\\(?:\n|.))*").match(text, at).end()
            return self._make(name, "macro", at, line_start, stop, definition=True)
        scopes = self.around(at)
        scope = scopes[-1] if scopes else None
        functions = [s for s in scopes if s.kind == "function"]
        types = [s for s in scopes if s.kind in ("class", "enum")]
        inside = next((s for s in functions if at >= s.body), None)
        header = next((s for s in functions if at < s.body), None)
        container = scope.short if scope else ""
        after = re.compile(r"\s*").match(text, end).end()
        following, two = text[after : after + 1], text[after : after + 2]
        before = at - 1
        while before >= 0 and text[before].isspace():
            before -= 1
        previous = text[before : before + 1] if before >= 0 else ""
        if previous == "." or text[max(0, before - 1) : before + 1] == "->":
            return None
        if scope is not None and scope.kind == "enum" and at >= scope.body:
            alone = not text[line_start:at].strip()
            if (previous in "{," or alone) and following in (",", "=", "}", ""):
                stop = re.compile(r"[,}]").search(text, end)
                stop = stop.start() if stop else end
                return self._make(name, "value", at, at, stop, container)
        begin = at
        if previous == ":" and text[before - 1 : before + 1] == "::":
            begin = self.qualifier_start(before - 1)
        statement = self._statement_start(at)
        typedef = re.match(r"\s*typedef\b", text[statement:at])
        if previous in "},*&" and previous and following in (";", ","):
            brace = text.rfind("}", max(0, at - 200), at)
            tail = re.fullmatch(r"\}[\s\w,*&]*", text[brace:at]) if brace >= 0 else None
            block = next((s for s in self.scopes if tail and s.end == brace + 1), None)
            if block and re.match(r"\s*typedef\b", text[block.start : block.body]):
                return self._make(name, "class", at, block.start, block.body, definition=True)
        if previous == "}" and following in (";", ",", "[", "="):
            block = next((s for s in self.scopes if s.end == before + 1), None)
            if block and block.kind in ("class", "enum"):
                local = (inside.start, inside.end) if inside else None
                kind = "field" if types and scope is types[-1] else "variable"
                found = self._make(name, kind, at, block.start, block.body, container, local)
                signature = f"{found.signature} {{ … }} {name}"
                return replace(found, signature=signature)
        pointer = re.search(
            r"\([\w:<>\s]*[*&^]\s*(?:const\s+)?$", text[max(statement, at - 120) : at]
        )
        if pointer and re.match(r"\s*(?:\[[^\]]*\]\s*)?\)\s*\(", text[end : end + 80]):
            stop = text.find(";", end)
            stop = stop if stop >= 0 else end
            kind = "alias" if typedef else "field" if types and scope is types[-1] else "variable"
            local = (inside.start, inside.end) if inside else None
            return self._make(name, kind, at, statement, stop, container, local)
        if re.search(r"\busing\s+$", text[statement:at]) and following == "=":
            stop = text.find(";", end)
            return self._make(name, "alias", at, statement, stop if stop >= 0 else end, container)
        found = self._type_before(begin)
        if found is None:
            return None
        type_start, words, boundary = found
        if not words:
            owner = next((s for s in reversed(types) if s.kind == "class"), None)
            if following == "(" and owner is not None and owner.short == name and not inside:
                if boundary in "" or boundary in ";{}:~)":
                    close = _closing(text, after)
                    stop = close + 1 if close >= 0 else end
                    return self._make(name, "function", at, at, stop, name, weak=True)
            if previous == "~":
                return None
            if self.suffix in _NESTING and boundary in ("", ";", "{", "}", "(", ",", ")"):
                if header is not None and following in (",", ")", ":", "=", "?"):
                    span = (header.start, header.end)
                    stop = self._annotated(end)
                    return self._make(name, "parameter", at, at, stop, header.short, span)
                if scope is not None and scope.kind == "class" and following in (":", "=", "?"):
                    stop = re.compile(r"[;}\n]|\Z").search(text, end).start()
                    return self._make(name, "field", at, at, stop, container)
            if boundary == ",":
                return self._later_declarator(name, at, end, statement, container, inside, header)
            return None
        head = text[type_start:begin]
        head_text = text[statement:at]
        if re.search(r"\b(?:class|struct|union|enum|interface)\s+(?:\w+\s+)*$", head):
            if following in ("", ";"):
                return self._make(name, "class", at, type_start, end, container, weak=True)
            if words == 1:
                return None
        if boundary in ("<", ",") and following in (",", ">", "="):
            generic = re.match(r"\s*template\s*<", text[statement:at])
            depth = head_text.count("<") - head_text.count(">") if generic else 0
            if depth > 0:
                local = (scope.start, scope.end) if scope and at < scope.body else None
                return self._make(name, "type parameter", at, type_start, end, container, local)
        if typedef:
            if following in (";", ",", "["):
                stop = text.find(";", end)
                return self._make(name, "alias", at, statement, stop, container)
            return None
        if boundary not in ("", ";", "{", "}", "(", ",", ":", ")", "<", ">", "]"):
            return None
        local = (inside.start, inside.end) if inside else None
        if following == "(":
            if boundary in ("(", ",", "<"):
                return None
            close = _closing(text, after)
            stop = close + 1 if close >= 0 else end
            if inside:
                if begin != at:
                    return None
                return self._make(name, "variable", at, type_start, stop, container, local)
            rest = re.compile(r"(?:[^;{}=]|=\s*(?:0|default|delete)\b)*").match(text, stop)
            owner = self._last_name(text[begin : at - 2]) if begin != at else container
            return self._make(name, "function", at, type_start, rest.end(), owner)
        if begin != at and following not in ("=", ";", "[", "{", "("):
            return None
        if following not in (";", "=", ",", ")", "[", "{", ":", ">") or two == "==":
            return None
        if following == ":" and two == "::":
            return None
        stop = self._variable_end(end)
        if boundary in ("(", ","):
            opening = self._open_paren(type_start)
            if opening < 0:
                if boundary == "," or following in (")", ">"):
                    return None
            elif header is not None:
                span = (header.start, header.end)
                return self._make(name, "parameter", at, type_start, stop, header.short, span)
            elif inside is not None:
                word = re.search(
                    r"(\w+|\])\s*(?:constexpr\s*)?$", text[max(0, opening - 40) : opening]
                )
                word = word[1] if word else ""
                allowed = {
                    "for": ("=", ":", ",", "{"),
                    "if": ("=", "{"),
                    "while": ("=",),
                    "switch": ("=",),
                    "catch": (")",),
                    "foreach": (),
                    "using": ("=",),
                    "fixed": ("=",),
                    "]": (",", ")", "="),
                }
                if following not in allowed.get(word, ()):
                    return None
            else:
                return None
        elif following in (")", ">"):
            return None
        kind = "field" if not inside and types and scope is types[-1] else "variable"
        if begin != at:
            container = self._last_name(text[begin : at - 2])
        return self._make(name, kind, at, type_start, stop, container, local)

    @staticmethod
    def _last_name(text: str) -> str:
        names = re.findall(r"\w+", re.sub(r"<[^<>]*>", "", text))
        return names[-1] if names else ""

    def _later_declarator(self, name, at, end, statement, container, inside, header):
        """The second name in a declaration such as int a, b;"""
        text = self.masked
        head = text[statement:at]
        if header is not None or head.count("(") != head.count(")") or len(head) > 600:
            return None
        first = re.match(
            r"\s*(?P<type>(?:[A-Za-z_][\w:]*(?:\s*<[^;{}]*?>)?[\s*&]+)+)[A-Za-z_]\w*\s*[,=\[{(]",
            head,
        )
        if not first or first["type"].split()[0] in _NOT_TYPES:
            return None
        following = re.match(r"\s*(.)", text[end : end + 200], re.DOTALL)
        if not following or following[1] not in ",;=[{":
            return None
        local = (inside.start, inside.end) if inside else None
        kind = "variable" if inside or not container else "field"
        base = self._make(name, kind, at, at, self._variable_end(end), container, local)
        return replace(base, signature=f"{_collapse(first['type'])} {base.signature}")

    def qualifier_start(self, colon: int) -> int:
        """Where a name such as a::B<int>::c begins, from the last double colon."""
        text, i = self.masked, colon
        while i > 0:
            while i > 0 and text[i - 1].isspace():
                i -= 1
            if text[i - 1] == ">":
                opening = self._angle_start(i - 1)
                if opening < 0:
                    return i
                i = opening
            j = i
            while j > 0 and (text[j - 1].isalnum() or text[j - 1] == "_"):
                j -= 1
            if j == i:
                return i
            i = j
            if text[max(0, i - 2) : i] != "::":
                return i
            i -= 2
        return i

    def _angle_start(self, close: int) -> int:
        text, depth = self.masked, 0
        for i in range(close, max(-1, close - 2000), -1):
            char = text[i]
            if char == ">" and text[i - 1 : i] != "-":
                depth += 1
            elif char == "<":
                depth -= 1
                if not depth:
                    return i
            elif char in ";{}":
                return -1
        return -1

    def _statement_start(self, at: int) -> int:
        text, depth = self.masked, 0
        for i in range(at - 1, max(-1, at - 4000), -1):
            char = text[i]
            if char in ")]":
                depth += 1
            elif char in "([":
                depth -= 1
            elif char in ";{}" and depth <= 0:
                return i + 1
            elif char == "\n" and re.match(r"[ \t]*#", text[i + 1 : i + 40]):
                stop = re.compile(r"(?:[^\\\n]|\\(?:\n|.))*").match(text, i + 1).end()
                return min(stop, at)
        return max(0, at - 4000)

    def _type_before(self, position: int) -> tuple[int, int, str] | None:
        """(start, number of words, character before) of the type in front of a name."""
        text = self.masked
        floor = max(0, position - 1500, self._statement_start(position))
        i, words, start = position, 0, position
        while i > floor:
            char = text[i - 1]
            if char.isspace() or char in "*&^?":
                i -= 1
                continue
            if char == ">" and text[i - 2 : i - 1] not in ("-", "="):
                opening = self._angle_start(i - 1)
                if opening < 0:
                    return None
                if re.search(r"\btemplate\s*$", text[max(0, opening - 20) : opening]):
                    break
                i = opening
                continue
            attribute = text.rfind("[[", floor, i) if text[i - 2 : i] == "]]" else -1
            if attribute >= 0:
                i = attribute
                continue
            if char == "]" and text[i - 2 : i - 1] in ("[", ",", "]"):
                i = text.rfind("[", floor, i)
                if i < 0:
                    return None
                continue
            if char.isalnum() or char == "_":
                j = i
                while j > floor and (text[j - 1].isalnum() or text[j - 1] == "_"):
                    j -= 1
                word = text[j:i]
                if word in _NOT_TYPES or word[0].isdigit():
                    return None
                while text[max(floor, j - 2) : j] == "::":
                    j -= 2
                    if j > floor and text[j - 1] == ">":
                        opening = self._angle_start(j - 1)
                        if opening < 0:
                            return None
                        j = opening
                    while j > floor and (text[j - 1].isalnum() or text[j - 1] in "_."):
                        j -= 1
                while self.suffix not in (".c", ".h") and text[j - 1 : j] == "." and j > floor:
                    j -= 1
                    while j > floor and (text[j - 1].isalnum() or text[j - 1] == "_"):
                        j -= 1
                if word not in ("public", "private", "protected") or self.suffix in (
                    ".cs",
                    ".java",
                ):
                    words += 1
                i = start = j
                continue
            break
        boundary = text[i - 1 : i] if i else ""
        if i <= floor and boundary not in ("(", ","):
            boundary = boundary if boundary in (";", "{", "}") else ""
        return start, words, boundary

    def _open_paren(self, position: int) -> int:
        """The parenthesis that is open at a position within its statement."""
        text, depth = self.masked, 0
        for i in range(position - 1, max(-1, position - 6000), -1):
            char = text[i]
            if char == ")":
                depth += 1
            elif char == "(":
                if not depth:
                    return i
                depth -= 1
            elif char in "{}" or (char == ";" and depth == 0 and not self._in_for(i)):
                return -1
        return -1

    def _in_for(self, semicolon: int) -> bool:
        head = self.masked[max(0, semicolon - 300) : semicolon]
        return bool(re.search(r"\bfor\s*\([^;{}]*(?:;[^;{}]*)?$", head))

    def _variable_end(self, end: int) -> int:
        """Behind the name and its initializer, before the separator."""
        text, depth = self.masked, 0
        for i in range(end, min(len(text), end + 400)):
            char = text[i]
            if char in "([{<" and not (char == "<" and depth == 0):
                depth += 1
            elif char in ")]}>" and not (char == ">" and text[i - 1] in "-="):
                if depth <= 0:
                    return i
                depth -= 1
            elif depth <= 0 and char in ",;":
                return i
            elif depth <= 0 and char == ":" and text[i + 1 : i + 2] != ":" and text[i - 1] != ":":
                if not re.match(r"\s*\d", text[i + 1 : i + 12]):
                    return i
        return min(len(text), end + 400)

    # declarations in other languages

    def _python_declaration(self, name: str, at: int) -> Declaration | None:
        text = self.masked
        end = at + len(name)
        line = self.line_of(at)
        begin = self.offset(line)
        head = text[begin:at]
        stop = text.find("\n", end)
        stop = len(text) if stop < 0 else stop
        rest = text[end:stop]
        scopes = self.around(at)
        header = next((s for s in scopes if s.kind == "function" and s.at < at < s.body), None)
        if header is not None:
            if re.search(r"[(,*]\s*$", text[header.at : at]) and re.match(r"\s*[,:=)]", rest + ")"):
                part = (
                    self._variable_end(end) if not re.match(r"\s*:", rest) else self._annotated(end)
                )
                span = (header.start, header.end)
                return self._make(name, "parameter", at, at, part, header.name, span)
            return None
        inner = [s for s in scopes if at >= s.body]
        function = next((s for s in reversed(inner) if s.kind == "function"), None)
        owner = next((s for s in reversed(inner) if s.kind == "class"), None)
        scope = inner[-1] if inner else None
        local = (function.start, function.end) if function else None
        if re.match(r"\s*(?:from\s+[\w.]+\s+)?import\b", head) or self._in_import(at):
            shown = re.search(r"\bas\s+$", head) or not re.match(r"\s+as\b", rest)
            if shown and not head.rstrip().endswith("."):
                return self._make(name, "module", at, begin, stop, "", local, weak=True)
            return None
        member = re.search(r"\b(?:self|cls)\.$", head)
        assigned = re.match(r"\s*(?::[^=\n]*)?=(?!=)|\s*:\s*[A-Za-z_\"\[]", rest)
        if member:
            if owner and assigned and not head[: member.start()].strip():
                return self._make(name, "field", at, at - 5, stop, owner.name)
            return None
        if head.rstrip().endswith("."):
            return None
        plain = not head.strip()
        targets = re.fullmatch(r"\s*\(?(?:[\w.*]+\s*,\s*)*\(?\*?", head)
        several = targets and re.match(r"\s*(?:,\s*[\w.*]+\s*)*,?\)?\s*=(?!=)", rest)
        loop = re.search(r"\bfor\s+\(?(?:[\w*]+\s*,\s*)*$", head) and re.match(
            r"\s*(?:,\s*[\w*]+\s*)*\)?\s+in\b", rest
        )
        named = re.search(r"\bas\s+\(?$", head)
        walrus = re.match(r"\s*:=", rest)
        if not ((plain and assigned) or several or loop or named or walrus):
            return None
        if function and re.search(
            rf"(?m)^\s*(?:global|nonlocal)\b.*\b{re.escape(name)}\b", text[function.body : at]
        ):
            return None
        kind = "field" if scope and scope.kind == "class" else "variable"
        container = scope.name if scope else ""
        return self._make(name, kind, at, begin, stop, container, local)

    def _annotated(self, end: int) -> int:
        """Behind a parameter with its annotation and default."""
        depth = 0
        for i in range(end, len(self.masked)):
            char = self.masked[i]
            if char in "([{":
                depth += 1
            elif char in ")]}":
                if not depth:
                    return i
                depth -= 1
            elif char == "," and not depth:
                return i
        return len(self.masked)

    def _in_import(self, at: int) -> bool:
        opening = self._open_paren(at)
        if opening < 0:
            return False
        return bool(re.search(r"\bimport\s*$", self.masked[max(0, opening - 12) : opening]))

    def _autoit_declaration(self, name: str, at: int) -> Declaration | None:
        begin = self._line_start(at)
        head = self.masked[begin:at]
        stop = self.masked.find("\n", at)
        stop = len(self.masked) if stop < 0 else stop
        rest = self.masked[at + len(name) : stop]
        function = next(iter(self.around(at)), None)
        local = (function.start, function.end) if function else None
        if function and at < function.body:
            return self._make(name, "parameter", at, at, at + len(name), function.name, local)
        declared = re.match(r"(?i)\s*(global|local|dim|static|const|enum)\b", head)
        if (
            declared
            and re.search(r"(?:[\w\s]|,|\]|\))$", head)
            and re.match(r"\s*(?:[=,\[]|$)", rest)
        ):
            shared = declared[1].lower() == "global" or not function
            span = None if shared else local
            return self._make(name, "variable", at, begin, stop, "", span)
        loop = re.match(r"(?i)\s*for\s+$", head)
        if loop or (not head.strip() and re.match(r"\s*=(?!=)", rest) and name.startswith("$")):
            return self._make(name, "variable", at, begin, stop, "", local, weak=not loop)
        return None

    def _asm_declaration(self, name: str, at: int) -> Declaration | None:
        begin = self._line_start(at)
        stop = self.masked.find("\n", at)
        stop = len(self.masked) if stop < 0 else stop
        if self.masked[begin:at].strip():
            return None
        rest = self.masked[at + len(name) : stop]
        found = re.match(
            r"(?i)\s*(?::|=|(?:macro|equ|struct?|segment|label|d[bwdqto]|byte|[dq]?word|real\d)\b)",
            rest,
        )
        if not found:
            return None
        kind = "macro" if re.match(r"(?i)\s*(?:macro|equ|=)", rest) else "variable"
        kind = "function" if rest.lstrip().startswith(":") else kind
        return self._make(name, kind, at, begin, stop, definition=True)

    def _sql_declaration(self, name: str, at: int) -> Declaration | None:
        text = self.masked
        statement = text.rfind(";", 0, at) + 1
        head = text[statement:at]
        created = re.search(
            r"(?is)\bcreate\b.{0,200}?\b(table|procedure|function|view|trigger|event|index|type|database)\s+"
            r"(?:if\s+not\s+exists\s+)?(?:[`\"\[]?\w+[`\"\]]?\s*\.\s*)?[`\"\[]?$",
            head,
        )
        line = self._line_start(at)
        stop = text.find("\n", at)
        stop = len(text) if stop < 0 else stop
        if created:
            kind = {"table": "class", "view": "class", "type": "class"}.get(created[1].lower())
            begin = statement + created.start()
            end = stop if kind else self._sql_header(at + len(name))
            return self._make(name, kind or "function", at, begin, end, definition=True)
        if re.search(r"(?i)\bdeclare\s+(?:\w+\s*,\s*)*$", head):
            return self._make(name, "variable", at, line, stop)
        table = re.search(
            r"(?is)\bcreate\s+(?:temporary\s+)?table\s+(?:if\s+not\s+exists\s+)?(?:\S+\.)?[`\"\[]?(\w+)",
            head,
        )
        if (
            table
            and not text[line:at].strip(' \t`"[')
            and re.match(r"[`\"\]]?\s+\w+", text[at + len(name) : stop])
        ):
            return self._make(name, "field", at, line, stop, table[1])
        return None

    def _sql_header(self, end: int) -> int:
        paren = re.compile(r"[`\"\]]?\s*\(").match(self.masked, end)
        close = _closing(self.masked, paren.end() - 1) if paren else -1
        return close + 1 if close >= 0 else end

    def _script_declaration(self, name: str, at: int) -> Declaration | None:
        begin = self._line_start(at)
        stop = self.masked.find("\n", at)
        stop = len(self.masked) if stop < 0 else stop
        head, rest = self.masked[begin:at], self.masked[at + len(name) : stop]
        if (
            re.search(r"(?i)\b(?:function|def|sub|macro|filter)[\s(]+$", head)
            or re.match(r"\s*\(\s*\)\s*\{?", rest)
            and not head.strip()
        ):
            return self._make(name, "function", at, begin, stop, definition=True)
        if re.search(r"(?i)\b(?:add_library|add_executable|option|set|project)\s*\(\s*$", head):
            return self._make(name, "variable", at, begin, stop)
        if re.fullmatch(r"(?i)\s*(?:export\s+|local\s+|declare\s+|set\s+)?\$?", head) and re.match(
            r"\s*[:?+]?=(?!=)", rest
        ):
            return self._make(name, "variable", at, begin, stop)
        return None

    # text around a declaration

    def _trim(self, text: str) -> str:
        lines = [line.rstrip() for line in text.expandtabs(4).split("\n") if line.strip()]
        if not lines:
            return ""
        first = lines[0].lstrip()
        rest = lines[1:]
        margin = min((len(s) - len(s.lstrip()) for s in rest), default=0)
        column = 4 if rest and margin and not rest[-1].lstrip().startswith((")", "}")) else 0
        shown = [first, *(" " * column + line[margin:] for line in rest)]
        if len(shown) > MAX_SIGNATURE:
            shown = [*shown[:MAX_SIGNATURE], "…"]
        return "\n".join(line[:240] for line in shown).rstrip(" ,")

    def _is_comment(self, line: int) -> bool:
        """A line that holds nothing but a comment."""
        if not 1 <= line <= len(self.starts):
            return False
        begin = self.offset(line)
        text = self.line_text(line)
        return bool(text.strip()) and not self.code[begin : begin + len(text)].strip()

    def _doc_above(self, line: int) -> str:
        current = line - 1
        skipped = 0
        while current > 0 and skipped < 6:
            text = self.line_text(current).strip()
            above = (
                text.startswith(("@", "template", "[[", "[", "#["))
                and self.family in ("c", "python")
                and not text.endswith(";")
            )
            if not above or self._is_comment(current):
                break
            current -= 1
            skipped += 1
        lines = []
        while self._is_comment(current) and len(lines) < 60:
            lines.append(self.line_text(current))
            current -= 1
        return clean_comment("\n".join(reversed(lines)))

    def _doc_beside(self, end: int) -> str:
        line = self.line_of(end)
        begin = self.offset(line)
        text = self.line_text(line)
        code = self.code[begin : begin + len(text)]
        size = len(code.rstrip())
        # another declaration may follow on the same line
        if size == len(text.rstrip()) or re.search(r"\w", code[max(0, end - begin) :]):
            return ""
        return clean_comment(text[size:])

    def _docstring(self, body: int) -> str:
        found = re.compile(
            r"\s*[rRuU]?(?:\"\"\"(.*?)\"\"\"|'''(.*?)'''|\"([^\"\n]*)\"|'([^'\n]*)')", re.DOTALL
        ).match(self.code, body)
        if not found:
            return ""
        lines = next(g for g in found.groups() if g is not None).strip().split("\n")
        return _limit("\n".join(line.strip() for line in lines))


def _limit(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text if len(text) <= MAX_DOC else text[:MAX_DOC].rsplit(" ", 1)[0] + " …"


def clean_comment(text: str) -> str:
    """The words of a comment, without markers, tags and decoration."""
    text = text.strip()
    if not text:
        return ""
    text = re.sub(r"^/\*+!?<?|\*+/$", "", text)
    text = re.sub(r"^<(?:#|!--)|(?:#|--)>$", "", text)
    lines = []
    for line in text.split("\n"):
        line = re.sub(
            r"^\s*(?:/{2,}[!<]*|/\*+!?<?|\*+/?(?!\w)|#+(?!\w*:)|;+|--+|(?i:rem\b)|::)", "", line
        )
        line = re.sub(r"\*+/\s*$", "", line).strip()
        if re.fullmatch(r"[\W_]*", line):
            line = ""
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r'<(?:param|typeparam)\s+name="([^"]*)"\s*>', r"\1: ", text)
    text = re.sub(r"<returns>\s*", "Returns ", text)
    text = re.sub(r'<(?:see|paramref|seealso)\b[^>]*?"(?:\w:)?([^"]*)"\s*/>', r"\1", text)
    text = re.sub(
        r"</?(?:summary|param|typeparam|returns|remarks|para|c|code|value|b|i|br)\b[^>]*>", "", text
    )
    text = re.sub(r"[@\\](?:brief|details|short|summary)\b[ \t]*", "", text)
    text = re.sub(r"[@\\](?:t?param)(?:\[[^\]]*\])?[ \t]+(\w+)", r"\1:", text)
    text = re.sub(r"[@\\]returns?\b", "Returns", text)
    return _limit("\n".join(line.strip() for line in text.split("\n")))


def outline(text: str, path: str) -> tuple[Scope, ...]:
    return CodeFile(path, text).scopes if family(path) else ()


def chain(scopes: tuple[Scope, ...], line: int) -> list[Scope]:
    """Named scopes around a line, from the outside in."""
    found = [s for s in scopes if s.line <= line <= s.last and s.name]
    functions = [s for s in found if s.kind == "function"]
    # helpers inside a function would only make the path longer
    return [s for s in found if s.kind != "function" or s is functions[-1]]

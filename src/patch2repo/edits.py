"""Editing the result of a patch: text round trips and turning an edit back into the patch."""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass

from .patch import FileChange, PatchError

MAX_EDIT_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Editable:
    """Text that encodes back to exactly the original bytes."""

    text: str
    encoding: str
    bom: bytes
    newline: str

    def encode(self, text: str) -> bytes:
        try:
            body = text.replace("\n", self.newline).encode(self.encoding)
        except UnicodeEncodeError as exc:
            raise PatchError(
                f"A character cannot be saved as {self.encoding}: {text[exc.start : exc.end]!r}"
            ) from exc
        return self.bom + body


def editable(content: bytes | None) -> Editable:
    if content is None:
        raise PatchError("This file has no content after the patch.")
    if len(content) > MAX_EDIT_BYTES:
        raise PatchError("Files over 4 MiB cannot be edited here.")
    if b"\x00" in content:
        raise PatchError("Binary files cannot be edited here.")
    bom = codecs.BOM_UTF8 if content.startswith(codecs.BOM_UTF8) else b""
    body = content[len(bom) :]
    for encoding in ("utf-8", "cp1252"):
        try:
            text = body.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise PatchError("The file is neither UTF-8 nor Windows-1252 text.")
    if bom and encoding != "utf-8":
        raise PatchError("The file has a UTF-8 marker but is not valid UTF-8.")
    newline = "\n"
    if "\r\n" in text:
        if re.search(r"\r(?!\n)|(?<!\r)\n", text):
            raise PatchError("The file mixes Windows and Unix line endings.")
        newline = "\r\n"
        text = text.replace("\r\n", "\n")
    elif "\r" in text:
        raise PatchError("The file uses old Mac line endings.")
    if re.search(r"[\u2028\u2029]", text):
        raise PatchError("The file contains Unicode line separators.")
    result = Editable(text, encoding, bom, newline)
    if result.encode(text) != content:
        raise PatchError("The file would not keep its exact bytes after editing.")
    return result


def edit_blocker(change: FileChange) -> str:
    """Why the result of this file cannot be edited, or an empty string."""
    if change.binary:
        return "Binary files cannot be edited here."
    if change.kind == "Deleted":
        return "The patch deletes this file."
    if change.kind in ("Renamed", "Copied"):
        return "Renamed and copied files cannot be edited here. Edit the patch in the Patch tab."
    return ""


def modes(change: FileChange) -> tuple[str, str]:
    """Git modes before and after, from the file's patch section."""
    found = re.search(rb"(?m)^index [0-9a-f]+\.\.[0-9a-f]+ (\d{6})\r?$", change.raw)
    base = found.group(1).decode() if found else "100644"
    old = change.old_mode or base
    return old, change.new_mode or old

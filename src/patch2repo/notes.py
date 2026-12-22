"""Read the intent behind a patch: a delivery report beside it or a format-patch header."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from email.parser import BytesHeaderParser
from pathlib import Path

REPORT_NAME = "__README.html"
MAX_REPORT_BYTES = 4 * 1024 * 1024
_SCRIPT = re.compile(
    rb'<script[^>]*\bid="report-data"[^>]*>(?P<data>.*?)</script>', re.DOTALL | re.IGNORECASE
)


@dataclass(frozen=True)
class Item:
    text: str
    level: str = ""
    detail: str = ""
    command: str = ""
    label: str = ""


@dataclass(frozen=True)
class Notes:
    source: str
    title: str = ""
    state: str = ""
    state_note: str = ""
    todo: tuple[Item, ...] = ()
    summary: tuple[Item, ...] = ()
    problems: tuple[Item, ...] = ()
    checks: tuple[Item, ...] = ()
    commit: str = ""
    warnings: tuple[str, ...] = field(default=())

    @property
    def required(self) -> int:
        return sum(item.level == "required" for item in self.todo)

    @property
    def subject(self) -> str:
        return self.commit.split("\n", 1)[0].strip()


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _items(values, **keys) -> tuple[Item, ...]:
    result = []
    for value in values if isinstance(values, list) else ():
        if not isinstance(value, dict):
            continue
        item = Item(**{name: _text(value.get(source)) for name, source in keys.items()})
        if item.text:
            result.append(item)
    return tuple(result[:50])


def _same_name(value, name: str) -> bool:
    return isinstance(value, str) and Path(value.replace("\\", "/")).name.casefold() == name


def _report_data(html: bytes) -> dict | None:
    match = _SCRIPT.search(html)
    if not match:
        return None
    try:
        data = json.loads(match["data"].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def report_order(html: bytes) -> list[str]:
    """Patch names in the order the report says to apply them, lowercased."""
    data = _report_data(html) or {}
    order = []
    for group in ("commits", "repositories"):
        for entry in data.get(group) or ():
            value = entry.get("patch") if isinstance(entry, dict) else None
            if isinstance(value, str):
                name = Path(value.replace("\\", "/")).name.casefold()
                if name and name not in order:
                    order.append(name)
    return order


def parse_report(html: bytes, patch_name: str) -> Notes | None:
    """Extract the embedded report data; None unless the report describes this patch."""
    data = _report_data(html)
    if data is None:
        return None
    name = patch_name.casefold()
    commits = [c for c in data.get("commits") or () if isinstance(c, dict)]
    repositories = [r for r in data.get("repositories") or () if isinstance(r, dict)]
    listed = [c.get("patch") for c in commits] + [r.get("patch") for r in repositories]
    if not any(_same_name(value, name) for value in listed):
        return None
    commit = next((c for c in commits if _same_name(c.get("patch"), name)), None)
    message = _text(commit.get("message")) if commit else ""
    status = data.get("status") if isinstance(data.get("status"), dict) else {}
    checks = tuple(
        Item(_text(c.get("name")), _text(c.get("result")), _text(c.get("note")))
        for c in data.get("checks") or ()
        if isinstance(c, dict) and _text(c.get("name"))
    )[:50]
    return Notes(
        source=REPORT_NAME,
        title=_text(data.get("title"))[:200],
        state=_text(status.get("state")),
        state_note=_text(status.get("note")),
        todo=_items(
            data.get("attention"), text="text", level="level", detail="detail", command="command"
        ),
        summary=_items(data.get("summary"), text="text", label="label"),
        problems=_items(data.get("problems"), text="text", level="state", detail="resolution"),
        checks=checks,
        commit=message.replace("\r\n", "\n"),
    )


def parse_email(data: bytes) -> Notes | None:
    """Return the commit message of a single git format-patch email."""
    if not data.startswith(b"From "):
        return None
    head, separator, body = data.partition(b"\n\n")
    if not separator:
        return None
    headers = BytesHeaderParser().parsebytes(head.split(b"\n", 1)[-1] + b"\n\n")
    raw = headers.get("Subject")
    if not raw:
        return None
    try:
        subject = str(make_header(decode_header(raw)))
    except (UnicodeError, LookupError, ValueError):
        subject = str(raw)
    subject = re.sub(r"^\s*\[PATCH[^\]]*\]\s*", "", " ".join(subject.split()))
    text = body.decode("utf-8", "replace").replace("\r\n", "\n")
    description = re.split(r"(?m)^---\s*$|^diff --git ", text, maxsplit=1)[0].strip()
    message = subject + (f"\n\n{description}" if description else "")
    return Notes(source="patch header", title=subject, commit=message) if subject else None


def from_report(
    report: bytes | None, data: bytes, patch_name: str, warnings: tuple[str, ...] = ()
) -> Notes | None:
    """Prefer a report that names this patch, then the patch's own email header."""
    found = list(warnings)
    if report is not None:
        notes = parse_report(report, patch_name)
        if notes:
            if not notes.commit:
                email = parse_email(data)
                if email:
                    notes = Notes(**{**notes.__dict__, "commit": email.commit})
            return Notes(**{**notes.__dict__, "warnings": tuple(found)}) if found else notes
        found.append(f"{REPORT_NAME} in this folder describes a different patch.")
    email = parse_email(data)
    if email:
        return Notes(**{**email.__dict__, "warnings": tuple(found)})
    return Notes(source="", warnings=tuple(found)) if found else None


def read_report(folder: Path) -> tuple[bytes | None, str]:
    report = folder / REPORT_NAME
    try:
        if not report.is_file():
            return None, ""
        if report.stat().st_size > MAX_REPORT_BYTES:
            return None, f"{REPORT_NAME} is larger than 4 MiB and was skipped."
        return report.read_bytes(), ""
    except OSError as exc:
        return None, f"{REPORT_NAME} could not be read: {exc}"


def load(path: Path | None, data: bytes, patch_name: str) -> Notes | None:
    """Read the report next to a patch file, then fall back to the patch header."""
    report, warning = read_report(path.parent) if path is not None else (None, "")
    return from_report(report, data, patch_name, (warning,) if warning else ())

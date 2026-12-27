"""Lossless reading and editing of .env files, following Docker Compose's own (odd) rules.

Everything works on the whole text, because quoted values can span lines. An edit replaces only the
characters of one value. The rules were checked against `docker compose config`, for example:
only space + # starts a comment (a tab does not), and `K:v` is an assignment too.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

BLANK = "\t\v\f\r \x85\xa0"  # compose's isSpace, without the newline
SPACE = BLANK + "\n\u1680\u2028\u2029\u202f\u205f\u3000" + "".join(map(chr, range(0x2000, 0x200B)))
EXPORT = re.compile(rf"export[{BLANK}\n]+")
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "'": "'"}


@dataclass(frozen=True)
class Entry:
    key: str
    raw: str  # as written, without the quotes
    start: int  # span of `raw` in the text
    end: int
    line: int  # 1-based, where the value starts
    quote: str = ""  # ' or " or empty
    editable: bool = True


@dataclass(frozen=True)
class EnvFile:
    text: str
    entries: list[Entry] = field(default_factory=list)
    bad_lines: list[int] = field(default_factory=list)  # compose refuses the whole file because of these

    def get(self, key: str) -> Entry | None:
        """The last one wins, as in Compose."""
        return next((entry for entry in reversed(self.entries) if entry.key == key), None)

    def values(self) -> dict[str, str]:
        values: dict[str, str] = {}
        for entry in self.entries:
            values[entry.key] = _value(entry, values.get)
        return values

    def line_text(self, number: int) -> str:
        return self.text.split("\n")[number - 1].rstrip("\r")


def decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def parse(text: str) -> EnvFile:
    entries: list[Entry] = []
    bad: list[int] = []
    pos = 1 if text.startswith("\ufeff") else 0
    size = len(text)

    def line_end(at: int) -> int:
        end = text.find("\n", at)
        return size if end < 0 else end

    def line(at: int) -> int:
        return text.count("\n", 0, at) + 1

    while pos < size:
        if text[pos] in SPACE:
            pos += 1
            continue
        if text[pos] == "#":
            pos = line_end(pos)
            continue
        if match := EXPORT.match(text, pos):
            pos = match.end()
        key_start = pos
        while pos < size and text[pos] not in "=:\n" and (text[pos] in BLANK or _in_name(text[pos])):
            pos += 1
        key = text[key_start:pos].strip(SPACE)
        if pos == size or text[pos] == "\n":
            if not key or " " in key:
                bad.append(line(key_start))
            continue  # a bare name: taken from the shell, there is no value here
        if text[pos] not in "=:" or not key or " " in key:
            bad.append(line(key_start))
            pos = line_end(pos)
            continue
        pos += 1
        after_sign = pos
        while pos < size and text[pos] in BLANK:
            pos += 1
        if pos < size and text[pos] in "'\"":
            quote, start = text[pos], pos + 1
            end = _closing_quote(text, start, quote)
            if end < 0:
                bad.append(line(start))
                end = line_end(start)
                entries.append(Entry(key, text[start:end], start, end, line(start), quote, editable=False))
                pos = end
            else:
                entries.append(Entry(key, text[start:end], start, end, line(start), quote))
                pos = end + 1  # compose goes on parsing right after the quote
            continue
        end = line_end(pos)
        start, next_line = pos, end
        if text.startswith("#", pos) and pos > after_sign:
            # `K=   # note`: compose takes "# note" as the value. Nobody means that, and writing the new
            # value directly after the = gives a correct line.
            start = end = after_sign
        else:
            if (comment := text.find(" #", pos, end)) >= 0:
                end = comment
            end = start + len(text[start:end].rstrip(SPACE))
            if start == end:
                start = end = after_sign
        entries.append(Entry(key, text[start:end], start, end, line(start)))
        pos = next_line
    return EnvFile(text, entries, bad)


def set_value(text: str, key: str, raw: str) -> str:
    """Replace the value of `key`, or add it at the end. `raw` is written as it is, so it must not need quoting."""
    entry = parse(text).get(key)
    if entry is None:
        newline = "\r\n" if "\r\n" in text else "\n"
        separator = "" if not text.strip("\ufeff") or text.endswith("\n") else newline
        return f"{text}{separator}{key}={raw}{newline}"
    if not entry.editable:
        raise ValueError(f"line {entry.line} has a quote that is never closed")
    if re.search(r"[\r\n'\"\\]", raw) or raw != raw.strip(SPACE) or raw.startswith("#") or " #" in raw:
        raise ValueError("this value cannot be written without changing the quotes")
    return text[: entry.start] + raw + text[entry.end:]


def _in_name(char: str) -> bool:
    return char in "_.-[]" or char.isalnum()


def _closing_quote(text: str, start: int, quote: str) -> int:
    pos = start
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
        elif text[pos] == quote:
            return pos
        else:
            pos += 1
    return -1


def _value(entry: Entry, lookup: Callable[[str], str | None]) -> str:
    if entry.quote == "'":
        return entry.raw.replace("\\'", "'")
    raw = entry.raw
    if entry.quote:
        raw = re.sub(r"\\([nrt\"'\\])", lambda match: ESCAPES[match[1]], raw)
    return interpolate(raw, lookup)


# --- ${VAR} templates, in compose files and in .env values --------------------------


@dataclass(frozen=True)
class Var:
    name: str
    op: str = ""  # :- - :? ? :+ +
    arg: str = ""


VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def split_template(template: str) -> list[tuple[str | Var, int, int]]:
    """Literal pieces and variables with their position."""
    parts: list[tuple[str | Var, int, int]] = []
    pos = literal = 0

    def flush(until: int) -> None:
        if literal < until:
            parts.append((template[literal:until], literal, until))

    while (pos := template.find("$", pos)) >= 0:
        if template.startswith("$$", pos):
            flush(pos)
            parts.append(("$", pos, pos + 2))
            pos = literal = pos + 2
            continue
        if template.startswith("${", pos):
            end, depth = pos + 2, 1
            while end < len(template) and depth:
                depth += 1 if template.startswith("${", end) else -1 if template[end] == "}" else 0
                end += 1
            inner = template[pos + 2 : end - 1]
            name = VAR_NAME.match(inner)
            rest = inner[name.end():] if name else ""
            op = re.match(r":?[-?+]|", rest)[0]
            if depth or not name or (rest and not op):
                pos += 1
                continue
            var = Var(name[0], op, rest[len(op):])
        elif name := VAR_NAME.match(template, pos + 1):
            var, end = Var(name[0]), name.end()
        else:
            pos += 1
            continue
        flush(pos)
        parts.append((var, pos, end))
        pos = literal = end
    flush(len(template))
    return parts


def interpolate(template: str, lookup: Callable[[str], str | None]) -> str:
    out = []
    for part, _, _ in split_template(template):
        if isinstance(part, str):
            out.append(part)
            continue
        value = lookup(part.name)
        present = bool(value) if part.op.startswith(":") else value is not None
        if part.op.endswith("-") and not present:
            value = interpolate(part.arg, lookup)
        elif part.op.endswith("+"):
            value = interpolate(part.arg, lookup) if present else ""
        out.append(value or "")
    return "".join(out)

"""Test-input generation: fresh cases from a grammar and structure-aware mutation of cases.

:func:`generate_case` builds a new :class:`~behaves_like.model.Case` (arguments, input files
and stdin) from a :class:`~behaves_like.grammar.Grammar`.  :func:`mutate_case` derives a new
case from an existing one by editing its arguments or the content of its stdin or of one
input file, with operators that know the content's format.  Every decision is drawn from the
``random.Random`` passed in, so a whole run is reproducible from one seed.  The probabilities
quoted in the docstrings are approximate.
"""

from __future__ import annotations

import json
import math
import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from behaves_like.grammar import CONTENT_FORMATS, FlagSpec, Grammar, ValueSpec
from behaves_like.model import Case, bytes_of, text_of

__all__ = ["MAX_CONTENT", "content_format_for", "generate_case", "generate_content", "mutate_case"]

MAX_CONTENT = 256 * 1024  # no generated stdin or file content may exceed this many bytes

_WORDS = (
    *("apple", "Apple", "APPLE", "banana", "Banana", "cherry", "date", "Elder", "fig", "grape"),
    *("kiwi", "lemon", "Mango", "pear", "plum", "zebra", "a", "B", "the", "of", "it's", "co-op"),
)
_NON_ASCII = ("éclair", "naïve", "日本", "Ünïcode")
_NAMES = (
    *("id", "name", "value", "count", "date", "title"),
    *("tag", "price", "city", "active", "note", "size"),
)
_BOUNDARIES = (0, -1, 1, 9, 10, 99, 100, 2147483648, 0.5, -0.0)
_ODD_CHARACTERS = "éß日Ü😀\u00a0\u200b\t\r\x00\x01\x1b\x7f"
_ODD_STRINGS = (
    "éclair 日本",
    "😀",
    "tab\there",
    "line\nbreak",
    'quote"inside',
    "back\\slash",
    "\x00\x1f",
    "\u2028",
    "</tag>",
    "",
)
_TABULAR = ("delimited", "csv")
_FILE_NAMES = {
    "csv": ("data", ".csv"),
    "json": ("input", ".json"),
    "kv": ("settings", ".conf"),
    "delimited": ("table", ".txt"),
}
_SUFFIX_FORMATS = {
    ".csv": "csv",
    ".tsv": "delimited",
    ".json": "json",
    ".jsonl": "json",
    ".conf": "kv",
    ".ini": "kv",
    ".env": "kv",
    ".properties": "kv",
    ".md": "text",
}
_LINE_EDITS = (  # line operators, each repeated in proportion to its weight
    *("delete", "duplicate", "number") * 10,
    *("swap", "insert") * 8,
    *("case", "pad", "splice") * 6,
    *("shuffle", "blank", "character", "newline") * 5,
    *("reverse", "crlf") * 3,
)
_GROWTH_EDITS = ("long", "repeat")  # line operators that make content large
_ARGUMENT_EDITS = (  # argument operators, each repeated in proportion to its weight
    *("revalue",) * 4,
    *("add flag",) * 3,
    *("respell", "remove", "add operand", "drop operand") * 2,
    *("duplicate", "swap", "missing file"),
)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_QUOTED = re.compile(r'"[^"\\]*"')
_INVALID = object()  # what _loads returns for text that is not JSON

_R = TypeVar("_R")


def _encode(text: str) -> bytes:
    """UTF-8 bytes of ``text``, undoing :func:`text_of`; stray surrogates are kept as they are."""
    try:
        return bytes_of(text)
    except UnicodeEncodeError:
        return text.encode("utf-8", "surrogatepass")


def _cap(data: bytes) -> bytes:
    """Limit content to MAX_CONTENT bytes, cutting after the last whole line that fits."""
    if len(data) <= MAX_CONTENT:
        return data
    end = data.rfind(b"\n", 0, MAX_CONTENT) + 1  # 0 when no line ends within the limit
    return data[: end or MAX_CONTENT]


def _split(text: str) -> tuple[list[str], bool]:
    """Lines of ``text`` and whether the last one ends with a newline; :func:`_join` undoes it."""
    if text.endswith("\n"):
        return text[:-1].split("\n"), True
    return (text.split("\n") if text else []), False


def _join(lines: Sequence[str], final: bool) -> str:
    return "\n".join(lines) + ("\n" if final and lines else "")


def _suffix(name: str) -> str:
    """File extension with its dot, lower-cased ("" when the name has none)."""
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def _mentions(args: Iterable[str]) -> set[str]:
    """Every string an argument may name a file with: itself or a value attached to an option."""
    found: set[str] = set()
    for arg in args:
        found.update((arg, arg.partition("=")[2], arg[2:]))
    return found


def _pad(text: str, rng: random.Random, blanks: Sequence[str] = (" ", "  ", "   ")) -> str:
    """Add leading or trailing blanks."""
    return rng.choice(blanks) + text if rng.random() < 0.5 else text + rng.choice(blanks)


def _garble(text: str, rng: random.Random, tokens: Sequence[str]) -> str:
    """A near miss of ``text``: a character dropped, doubled or swapped with its neighbour, a
    digit changed, or a token appended."""
    way = rng.randrange(5)
    at = rng.randrange(len(text)) if text else 0
    digits = [index for index, char in enumerate(text) if char.isdigit()]
    if way == 0:
        return text[:at] + text[at + 1 :]
    if way == 1:
        return text[:at] + text[at : at + 1] + text[at:]
    if way == 2:
        return text[:at] + text[at + 1 : at + 2] + text[at : at + 1] + text[at + 2 :]
    if way == 3 and digits:
        at = rng.choice(digits)
        return text[:at] + str(rng.randrange(10)) + text[at + 1 :]
    return text + rng.choice(("", " ", ",")) + rng.choice(tokens)


def _number(rng: random.Random) -> str:
    """A numeric token: mostly small integers, also negative, large, decimal and zero-padded."""
    roll = rng.random()
    if roll < 0.55:
        return str(rng.randint(0, 20))
    if roll < 0.68:
        return str(-rng.randint(1, 50))
    if roll < 0.78:
        return str(rng.choice((100, 1000, 65536, 2147483647, 2147483648, 10**12)))
    if roll < 0.92:
        return f"{rng.randint(-9, 99)}.{rng.randint(0, 99)}"
    return "0" * rng.randint(1, 2) + str(rng.randint(0, 99))


def _plain(number: float) -> str:
    """Ordinary notation without a needless ".0"."""
    return str(int(number)) if float(number).is_integer() else str(number)


def _fields(line: str, delimiter: str, quoted: bool) -> list[str]:
    """Split a row at its delimiters; with ``quoted``, not at those inside double quotes."""
    if not quoted or '"' not in line:
        return line.split(delimiter)
    fields: list[str] = []
    start = at = 0
    inside = False
    while at < len(line):
        if line[at] == '"':
            inside = not inside
        elif not inside and line.startswith(delimiter, at):
            fields.append(line[start:at])
            start = at = at + len(delimiter)
            continue
        at += 1
    return [*fields, line[start:]]


def _quote(field: str, delimiter: str, rng: random.Random) -> str:
    """Quote a CSV field, usually after embedding a delimiter, a quote, a newline or a space."""
    if len(field) > 1 and field[0] == field[-1] == '"':
        field = field[1:-1].replace('""', '"')
    at = rng.randint(0, len(field))
    field = field[:at] + rng.choice(("", delimiter, '"', "\n", " ")) + field[at:]
    return '"' + field.replace('"', '""') + '"'


def _loads(text: str) -> Any:
    """The parsed JSON document, or ``_INVALID`` when ``text`` is not one."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return _INVALID


def _layout(rng: random.Random, flat: bool = False) -> dict[str, Any]:
    """Arguments for ``json.dumps`` that select one of several layouts (one line if ``flat``)."""
    indent = None if flat else rng.choice((None, None, 2, 4, "\t"))
    compact = indent is None and rng.random() < 0.5
    return {
        "indent": indent,
        "separators": (",", ":") if compact else None,
        "ensure_ascii": rng.random() < 0.5,
    }


def _break_json(text: str, rng: random.Random) -> str:
    """Make a JSON document malformed: cut it short, add a trailing comma, turn a string into
    a bare word, or insert a stray comma, brace or bracket."""
    for _ in range(4):
        way = rng.randrange(4)
        at = rng.randint(0, len(text))
        body = text.rstrip()
        strings = list(_QUOTED.finditer(text)) if way == 2 else []
        if way == 0:
            broken = text[: max(at - 1, 0)]
        elif way == 1 and body[-1:] in ("]", "}"):
            broken = body[:-1] + "," + body[-1:] + text[len(body) :]
        elif strings:
            found = rng.choice(strings)
            broken = text[: found.start()] + rng.choice(_WORDS) + text[found.end() :]
        else:
            broken = text[:at] + rng.choice(",{}[]") + text[at:]
        if _loads(broken) is _INVALID:
            return broken
    return text + "}"


@dataclass(frozen=True)
class _Shape:
    """Size profile of one piece of content."""

    records: int = 0  # number of ordinary records
    long: int = 0  # length of one additional, very long record (0: none)
    fill: int = 0  # keep adding records until the content has this many bytes (0: no minimum)
    edge: bool = False  # degenerate content instead: empty, a lone newline, blank lines, ...

    @property
    def large(self) -> bool:
        return self.records >= 1200 or self.long > 0 or self.fill > 0


def _shape(rng: random.Random, small: int) -> _Shape:
    """70 % small, 22 % medium, 5 % edge, 3 % large (many records, a long record, or bulk)."""
    roll = rng.random()
    if roll < 0.70:
        return _Shape(rng.randint(0, small))
    if roll < 0.92:
        return _Shape(rng.randint(9, 60))
    if roll < 0.97:
        return _Shape(edge=True)
    kind = rng.randrange(3)
    if kind == 0:
        return _Shape(rng.randint(1200, 6000))
    if kind == 1:
        return _Shape(rng.randint(1, 4), long=rng.randint(2500, 9000))
    return _Shape(fill=rng.randint(70, 200) * 1024)


def _collect(
    shape: _Shape,
    rng: random.Random,
    make: Callable[[], _R],
    long: Callable[[int], _R],
    size: Callable[[_R], int],
) -> list[_R]:
    """The records of one piece of content, as its size profile asks for."""
    records = [make() for _ in range(shape.records)]
    if shape.long:
        records.insert(rng.randint(0, len(records)), long(shape.long))
    total = 0
    while total < shape.fill:
        records.append(make())
        total += size(records[-1])
    return records


def _compact_size(record: Any) -> int:
    """Bytes a JSON record takes in the most compact layout, its separator included."""
    return len(_encode(json.dumps(record, separators=(",", ":"), ensure_ascii=False))) + 1


class _Source:
    """Tokens and records for one piece of content, from the grammar's words and built-ins."""

    def __init__(self, fmt: str, grammar: Grammar, rng: random.Random, delimiter: str) -> None:
        self.fmt = fmt if fmt in CONTENT_FORMATS and fmt != "none" else "lines"
        self.rng = rng
        self.delimiter = delimiter or ","
        self.words = [word for word in grammar.words if word]
        self.lines = list(grammar.lines) if self.fmt in ("lines", "text") else []
        names = list(dict.fromkeys((*_NAMES, *self.words)))
        self.names = rng.sample(names, len(names))  # header, key and field names, shuffled
        self.columns = rng.randint(1, 5)  # usual number of fields in a row or keys in an object
        self.kinds = rng.choices(("any", "word", "number"), weights=(2, 1, 1), k=6)  # per column
        self.records: list[str] = []  # earlier records, to repeat from
        self.objects: list[dict[str, Any]] = []  # earlier JSON objects, to repeat from
        self.keys = 0  # number of distinct keys handed out to key=value lines

    def token(self, kind: str = "any") -> str:
        """One vocabulary token: a word, a number or, now and then, a non-ASCII word."""
        rng = self.rng
        if kind == "number" or (kind == "any" and rng.random() < 0.3):
            return _number(rng)
        roll = rng.random()
        if roll < 0.08:
            return rng.choice(_NON_ASCII)
        return rng.choice(self.words if self.words and roll < 0.6 else _WORDS)

    def record(self) -> str:
        """The next line, row or key=value line.  A quarter repeat an earlier record so that
        ties are common; key=value lines repeat only their keys, and less often."""
        rng = self.rng
        if self.records and self.fmt != "kv" and rng.random() < 0.25:
            record = self._again(rng.choice(self.records))
        else:
            record = self._fresh()
        self.records.append(record)
        return record

    def _again(self, record: str) -> str:
        """An earlier record once more: verbatim, in another case, or with one part replaced."""
        rng = self.rng
        roll = rng.random()
        if roll < 0.6:
            return record
        if roll < 0.75:
            return rng.choice((record.upper(), record.lower(), record.swapcase()))
        glue = self.delimiter if self.fmt in _TABULAR else " "
        parts = _fields(record, glue, self.fmt == "csv")
        parts[rng.randrange(len(parts))] = self.token().replace(glue, "")
        return glue.join(parts)

    def _fresh(self) -> str:
        """A new record: usually well-formed, sometimes empty or with extra spaces."""
        rng = self.rng
        roll = rng.random()
        if roll < (0.1 if self.fmt == "text" else 0.03):
            return ""
        if self.lines and rng.random() < 0.7:  # one of the spec's example lines, as it is
            record = rng.choice(self.lines)
        elif self.fmt in _TABULAR:
            count = self.columns + (rng.choice((-1, 1)) if rng.random() < 0.1 else 0)
            record = self.delimiter.join(self._field(column) for column in range(count))
        elif self.fmt == "kv":
            record = self._pair()
        elif self.fmt == "text" and rng.random() < 0.3:  # a longer sentence
            tokens = [self.token() for _ in range(rng.randint(5, 12))]
            tokens[rng.randrange(len(tokens) - 1)] += ","
            record = " ".join(tokens)
            record = record[:1].upper() + record[1:] + rng.choice(".!?")
        else:
            record = " ".join(self.token() for _ in range(rng.randint(1, 4)))
        if roll > 0.96:
            return _pad(record, rng)
        return record.replace(" ", "  ", 1) if roll > 0.94 else record

    def _field(self, column: int) -> str:
        text = self.token(self.kinds[column % len(self.kinds)])
        if self.fmt == "csv" and self.rng.random() < 0.15:
            return _quote(text, self.delimiter, self.rng)
        return text.replace(self.delimiter, "")

    def _pair(self) -> str:
        """A key=value line; occasionally a comment, a line without "=", a key used before or
        spaces around "="."""
        rng = self.rng
        roll = rng.random()
        value = " ".join(self.token() for _ in range(rng.randint(0, 2)))
        if roll < 0.07:
            return f"# {value}"
        if roll < 0.12:
            return value or self.token()
        if self.keys and roll < 0.2:
            key = self.key(rng.randrange(self.keys))
        else:
            key = self.key(self.keys)
            self.keys += 1
        return f"{key} = {value}" if roll > 0.9 else f"{key}={value}"

    def key(self, index: int) -> str:
        """The index-th distinct key: the names in turn, numbered once they run out."""
        name = self.names[index % len(self.names)]
        return name if index < len(self.names) else f"{name}{index // len(self.names) + 1}"

    def header(self) -> str:
        """A header row of distinct names; now and then one name appears twice."""
        names = [name.replace(self.delimiter, "") for name in self.names[: self.columns]]
        if len(names) > 1 and self.rng.random() < 0.1:
            names[-1] = names[0]
        return self.delimiter.join(names)

    def long(self, length: int) -> str:
        """One record of exactly ``length`` characters."""
        glue = self.rng.choice(("", " ", self.delimiter if self.fmt in _TABULAR else " "))
        text = f"{self.key(0)}=" if self.fmt == "kv" else ""
        while len(text) < length:
            text += self.token() + glue
        return text[:length]

    def json_value(self, kind: str = "any", depth: int = 0) -> Any:
        """A JSON value: string, number, true, false, null or, occasionally and only above
        ``depth`` 2, a nested array or object."""
        rng = self.rng
        roll = rng.random()
        if kind == "word" or (kind == "any" and roll < 0.3):
            return self.token("word")
        if kind == "number" or roll < 0.6:
            number = _number(rng)
            return float(number) if "." in number else int(number)
        if roll < 0.72:
            return roll < 0.66
        if roll < 0.8:
            return None
        if depth > 1 or roll < 0.86:
            return self.token()
        if roll < 0.93:
            return [self.json_value(depth=depth + 1) for _ in range(rng.randint(0, 3))]
        return {name: self.json_value(depth=depth + 1) for name in self.names[: rng.randint(1, 2)]}

    def json_object(self) -> dict[str, Any]:
        """An object with 1-4 of the names as keys, most objects sharing the same ones.  A
        quarter repeat an earlier object, sometimes with one value changed."""
        rng = self.rng
        if self.objects and rng.random() < 0.25:
            record = dict(rng.choice(self.objects))
            if rng.random() < 0.4:
                record[rng.choice(sorted(record))] = self.json_value()
        else:
            columns = list(range(min(self.columns, 4)))
            if rng.random() < 0.2:
                columns = sorted(rng.sample(range(5), rng.randint(1, 4)))
            kinds = [self.kinds[column] if rng.random() < 0.85 else "any" for column in columns]
            record = {
                self.names[column]: self.json_value(kind)
                for column, kind in zip(columns, kinds, strict=True)
            }
        self.objects.append(record)
        return record

    def edge(self) -> str:
        """Degenerate content: nothing, a lone newline, one unterminated record, blank lines or
        only whitespace."""
        rng = self.rng
        kind = rng.randrange(5)
        if kind == 0:
            return ""
        if kind == 1:
            return "\n"
        if kind == 2 and self.fmt == "json":
            return json.dumps(self.json_object(), **_layout(rng))
        if kind == 2:
            return self.record() or self.token()
        if kind == 3:
            return "\n" * rng.randint(2, 5)
        return rng.choice((" ", "\t", "  \n", " \n\t\n"))

    def document(self, shape: _Shape) -> str:
        """Content for a size profile, without its final newline."""
        rng = self.rng
        if self.fmt != "json":
            records = _collect(shape, rng, self.record, self.long, lambda r: len(_encode(r)) + 1)
            if (
                self.fmt in _TABULAR
                and records
                and rng.random() < (0.8 if self.fmt == "csv" else 0.3)
            ):
                records.insert(0, self.header())
            return "\n".join(records)
        weights = (64, 12, 0, 0, 0) if shape.large else (64, 12, 10, 7, 7)
        form = rng.choices(("array", "lines", "object", "scalar", "empty"), weights=weights)[0]
        if form == "object":
            text = json.dumps(self.json_object(), **_layout(rng))
        elif form == "scalar":
            text = json.dumps(self.json_value(depth=2), **_layout(rng))
        elif form == "empty":
            text = rng.choice(("[]", "{}"))
        else:
            layout = _layout(rng, flat=form == "lines")
            objects = _collect(
                shape, rng, self.json_object, lambda n: {self.names[0]: self.long(n)}, _compact_size
            )
            while True:  # an array or object lines; halved until the layout fits the limit
                if form == "lines":
                    text = "\n".join(json.dumps(record, **layout) for record in objects)
                else:
                    text = json.dumps(objects, **layout)
                if len(_encode(text)) <= MAX_CONTENT:
                    break
                objects = objects[: len(objects) // 2]
        return _break_json(text, rng) if rng.random() < 0.05 else text


def generate_content(fmt: str, grammar: Grammar, rng: random.Random, delimiter: str = ",") -> bytes:
    """Content for a stdin or input file of format ``fmt`` (one of ``CONTENT_FORMATS``).

    Size profile: 70 % small (0-8 records), 22 % medium (9-60), 5 % edge (empty, a single
    newline, one record without a newline, only blank lines, only whitespace) and 3 % large
    (1200-6000 short records, a record of 2500-9000 characters among a few normal ones, or
    70-200 KiB in total); never more than ``MAX_CONTENT`` bytes.  Records are built from
    ``grammar.words`` and built-in tokens: words in mixed case, numbers of many shapes and a
    few non-ASCII words.  A quarter of the records repeat an earlier one, some are empty or
    carry extra spaces, and 85 % of non-edge content ends with a newline.

    ``lines`` and ``text`` hold 1-4 tokens per line (``text`` also longer sentences and blank
    lines).  ``delimited`` and ``csv`` keep one column count of 1-5 for most rows and often
    start with a header row; ``csv`` also quotes some fields.  ``json`` is usually an array
    of objects, sometimes a single object, a scalar, an empty container or newline-delimited
    objects, in varied layouts and 5 % of the time malformed.  ``kv`` holds ``key=value``
    lines with occasional comments, blank lines, repeated keys and lines without ``=``.
    ``none`` is always empty; an unknown format is treated as ``lines``.
    """
    if fmt == "none":
        return b""
    source = _Source(fmt, grammar, rng, delimiter)
    shape = _shape(rng, 6 if source.fmt == "json" else 8)
    if shape.edge:
        return _cap(_encode(source.edge()))
    text = source.document(shape)
    if text and rng.random() < 0.85:
        text += "\n"
    return _cap(_encode(text))


def _edit_lines(
    lines: list[str], final: bool, way: str, source: _Source, others: Sequence[Case]
) -> bool:
    """Apply the line operator ``way`` in place; returns whether the last line still ends with
    a newline."""
    rng = source.rng
    at = rng.randrange(len(lines))
    gap = rng.randint(0, len(lines))
    line = lines[at]
    if way == "delete":
        del lines[at]
    elif way == "duplicate":
        lines.insert(at, line)
    elif way == "swap":
        other = rng.randrange(len(lines))
        lines[at], lines[other] = lines[other], line
    elif way == "reverse":
        lines.reverse()
    elif way == "shuffle":
        rng.shuffle(lines)
    elif way == "blank":
        lines.insert(gap, "")
    elif way == "insert":  # a line from the vocabulary
        lines.insert(gap, source.record())
    elif way == "case":
        lines[at] = rng.choice((line.upper(), line.lower(), line.swapcase(), line.title()))
    elif way == "pad":
        lines[at] = _pad(line, rng, (" ", "  ", "\t"))
    elif way == "number":  # a number becomes a boundary value
        numeric = [index for index, text in enumerate(lines) if _NUMBER.search(text)]
        if numeric:
            at = rng.choice(numeric)
            found = rng.choice(list(_NUMBER.finditer(lines[at])))
            boundary = str(rng.choice(_BOUNDARIES))
            lines[at] = lines[at][: found.start()] + boundary + lines[at][found.end() :]
    elif way == "character":  # a non-ASCII or control character
        spot = rng.randint(0, len(line))
        lines[at] = line[:spot] + rng.choice(_ODD_CHARACTERS) + line[spot:]
    elif way == "splice":  # a run of lines from another case
        donors = [
            content
            for case in others
            for content in (case.stdin, *(content for _, content in case.files))
            if content
        ]
        if donors:
            donor = _split(text_of(rng.choice(donors)))[0]
            start = rng.randrange(len(donor))
            lines[gap:gap] = donor[start : start + rng.randint(1, 8)]
    elif way == "newline":
        return not final
    elif way == "crlf":
        end = len(lines) if final else len(lines) - 1
        lines[:end] = [text if text.endswith("\r") else text + "\r" for text in lines[:end]]
    elif way == "long":
        lines.append(source.long(rng.randint(2500, 9000)))
    else:  # repeat everything until there are more than 1200 lines or more than 70 KiB
        size = sum(len(text) + 1 for text in lines)
        lines *= min(1200 // len(lines), 70 * 1024 // size) + 1
    return final


def _edit_row(lines: list[str], source: _Source) -> None:
    """Apply one row operator in place: delete, duplicate, empty or (CSV) quote a field, change
    the delimiter of one row, add a row of another width, or swap two columns everywhere."""
    rng, glue, quoted = source.rng, source.delimiter, source.fmt == "csv"
    rows = [_fields(line, glue, quoted) for line in lines]
    at = rng.randrange(len(rows))
    fields = rows[at]
    spot = rng.randrange(len(fields))
    way = rng.randrange(7 if quoted else 6)
    if way == 0:
        del fields[spot]
    elif way == 1:
        fields.insert(spot, fields[spot])
    elif way == 2:
        fields[spot] = ""
    elif way == 3:
        lines[at] = rng.choice([other for other in ",;\t| :" if other != glue]).join(fields)
        return
    elif way == 4:
        count = len(fields) + (rng.choice((-1, 1)) if len(fields) > 1 else 1)
        row = [source.token().replace(glue, "") for _ in range(count)]
        rows.insert(rng.randint(0, len(rows)), row)
    elif way == 5:
        left, right = (
            rng.sample(range(max(len(row) for row in rows)), 2) if len(fields) > 1 else (0, 0)
        )
        for row in rows:
            if len(row) > max(left, right):
                row[left], row[right] = row[right], row[left]
    else:
        fields[spot] = _quote(fields[spot], glue, rng)
    lines[:] = [glue.join(row) for row in rows]


def _edit_pair(lines: list[str], source: _Source) -> None:
    """Apply one key=value operator in place: drop the "=", empty the value or the key, repeat
    the key with another value, put spaces around "=", or comment the line out."""
    rng = source.rng
    pairs = [index for index, line in enumerate(lines) if "=" in line]
    if not pairs:
        return
    at = rng.choice(pairs)
    key, _, value = lines[at].partition("=")
    way = rng.randrange(6)
    if way == 0:
        lines[at] = key + rng.choice(("", " ")) + value
    elif way == 1:
        lines[at] = f"{key}="
    elif way == 2:
        lines[at] = f"={value}"
    elif way == 3:
        lines.insert(at + 1, f"{key}={source.token()}")
    elif way == 4:
        lines[at] = f"{key.rstrip()} = {value.lstrip()}"
    else:
        lines[at] = f"#{lines[at]}"


def _mutate_lines(text: str, source: _Source, others: Sequence[Case]) -> str:
    """Apply one operator to line-oriented content: 4 % a growth operator, otherwise a line
    operator or, for rows and key=value lines, often one that knows their structure."""
    rng = source.rng
    lines, final = _split(text)
    roll = rng.random()
    if roll < 0.04:
        final = _edit_lines(lines, final, rng.choice(_GROWTH_EDITS), source, others)
    elif roll < 0.44 and source.fmt in _TABULAR:
        _edit_row(lines, source)
    elif roll < 0.44 and source.fmt == "kv":
        _edit_pair(lines, source)
    else:
        final = _edit_lines(lines, final, rng.choice(_LINE_EDITS), source, others)
    return _join(lines, final)


def _retype(value: Any, rng: random.Random) -> Any:
    """``value`` as another JSON type, keeping what it says where there is a natural way."""
    if isinstance(value, bool):
        return rng.choice((int(value), str(value).lower()))
    if isinstance(value, int | float):
        return rng.choice((str(value), bool(value), None))
    if isinstance(value, str):
        number = _loads(value)
        if isinstance(number, int | float) and not isinstance(number, bool):
            return number
        return rng.choice((None, True, 0, [value]))
    if isinstance(value, list):
        return rng.choice(({str(index): item for index, item in enumerate(value)}, None, ""))
    if isinstance(value, dict):
        return rng.choice(([value[key] for key in sorted(value)], None, ""))
    return rng.choice(("", 0, False, "null"))


def _edit_tree(root: list[Any], source: _Source) -> None:
    """Apply one tree operator to the JSON value held in ``root[0]``."""
    rng = source.rng
    slots: list[tuple[Any, Any]] = [(root, 0)]  # every position as (container, key or index)
    done = 0
    while done < len(slots):
        node = slots[done][0][slots[done][1]]
        if isinstance(node, dict):
            slots.extend((node, key) for key in sorted(node))
        elif isinstance(node, list):
            slots.extend((node, index) for index in range(len(node)))
        done += 1
    nodes = [holder[key] for holder, key in slots]
    objects = [node for node in nodes if isinstance(node, dict)]
    filled = [node for node in nodes if isinstance(node, dict | list) and node]
    arrays = [node for node in filled if isinstance(node, list)]
    keyed = [node for node in filled if isinstance(node, dict)]
    wide = [node for node in keyed if len(node) > 1]
    numbers = [
        slot
        for slot, node in zip(slots, nodes, strict=True)
        if isinstance(node, int | float) and not isinstance(node, bool)
    ]
    holder, key = rng.choice(slots)
    for way in rng.sample(range(10), 10):  # the first operator this tree has a place for
        if way == 0 and keyed:  # delete a key
            node = rng.choice(keyed)
            del node[rng.choice(sorted(node))]
        elif way == 1 and objects:  # add a key
            node = rng.choice(objects)
            unused = [name for name in source.names[:8] if name not in node]
            node[rng.choice(unused) if unused else f"key{len(node)}"] = source.json_value()
        elif way == 2 and numbers:  # a number becomes a boundary value
            target, spot = rng.choice(numbers)
            target[spot] = rng.choice(_BOUNDARIES)
        elif way == 3 and filled:  # empty a container
            rng.choice(filled).clear()
        elif way == 4 and arrays:  # duplicate an array element
            node = rng.choice(arrays)
            spot = rng.randrange(len(node))
            node.insert(spot, node[spot])
        elif way == 5 and wide:  # reorder keys: one that is not last moves to the end
            node = rng.choice(wide)
            last = next(reversed(node))
            name = rng.choice([name for name in sorted(node) if name != last])
            node[name] = node.pop(name)
        elif way == 6:  # change a value's type
            holder[key] = _retype(holder[key], rng)
        elif way == 7:  # wrap a value in an array
            holder[key] = [holder[key]]
        elif way == 8:  # nest a value one level deeper
            holder[key] = {source.names[0]: holder[key]}
        elif way == 9:  # a unicode or escape-heavy string
            holder[key] = rng.choice(_ODD_STRINGS)
        else:
            continue
        return


def _mutate_json(text: str, source: _Source, others: Sequence[Case]) -> str:
    """Mutate a JSON document as a tree and write it in a new layout (10 %: break its syntax
    instead); text that is not JSON is mutated as lines."""
    rng = source.rng
    root = [_loads(text)]
    if root[0] is _INVALID:
        return _mutate_lines(text, source, others)
    if rng.random() < 0.1:
        return _break_json(text, rng)
    _edit_tree(root, source)
    try:
        return json.dumps(root[0], **_layout(rng)) + ("\n" if text.endswith("\n") else "")
    except (ValueError, RecursionError):
        return _mutate_lines(text, source, others)


def _mutate_content(
    data: bytes,
    fmt: str,
    delimiter: str,
    grammar: Grammar,
    rng: random.Random,
    others: Sequence[Case],
) -> bytes:
    """Mutated content of a stdin or input file; empty content is replaced by generated one."""
    if not data:
        return generate_content(fmt, grammar, rng, delimiter)
    source = _Source(fmt, grammar, rng, delimiter)
    mutate = _mutate_json if source.fmt == "json" else _mutate_lines
    text = changed = text_of(data)
    for _ in range(4):  # an operator can leave this particular content as it is
        changed = mutate(text, source, others)
        if changed != text:
            break
    return _cap(_encode(changed))


@dataclass
class _Role:
    """What the grammar says about one argument."""

    kind: str  # "flag", "inline" (flag and value in one argument), "value", "operand", "other"
    flag: FlagSpec | None = None  # the option this argument spells or belongs to
    spec: ValueSpec | None = None  # type of the value the argument carries, when known
    prefix: str = ""  # for "inline": what precedes the value ("--name=" or "-k")


def _classify(args: Sequence[str], grammar: Grammar) -> list[_Role]:
    """Role of every argument: option, option value, operand (matched to the grammar's
    positionals) or other ("--" and options the grammar does not know)."""
    flags = {name: flag for flag in grammar.flags for name in flag.names}
    roles: list[_Role] = []
    pending: FlagSpec | None = None  # option whose separate value comes next
    literal = False  # after "--" everything is an operand
    for arg in args:
        name = arg.partition("=")[0]
        if pending is not None:
            roles.append(_Role("value", pending, pending.value))
            pending = None
        elif literal:
            roles.append(_Role("operand"))
        elif arg in flags:
            roles.append(_Role("flag", flags[arg]))
            pending = flags[arg] if flags[arg].value is not None else None
        elif name != arg and name in flags and flags[name].value is not None:
            roles.append(_Role("inline", flags[name], flags[name].value, f"{name}="))
        elif arg[:2] in flags and flags[arg[:2]].value is not None and arg[:2] != "--":
            roles.append(_Role("inline", flags[arg[:2]], flags[arg[:2]].value, arg[:2]))
        elif len(arg) > 1 and arg.startswith("-"):
            literal = arg == "--"
            roles.append(_Role("other"))
        else:
            roles.append(_Role("operand"))
    operands = [role for role in roles if role.kind == "operand"]
    takes = []  # operands per positional: its minimum first, then up to its maximum, in order
    left = len(operands)
    for positional in grammar.positionals:
        takes.append(min(max(positional.min, 0), left))
        left -= takes[-1]
    for index, positional in enumerate(grammar.positionals):
        extra = min(max(positional.max - takes[index], 0), left)
        takes[index] += extra
        left -= extra
    if takes:
        takes[-1] += left  # surplus operands count as the last positional
    specs = (
        positional.value
        for positional, take in zip(grammar.positionals, takes, strict=True)
        for _ in range(take)
    )
    for role, spec in zip(operands, specs, strict=False):
        role.spec = spec
    return roles


def content_format_for(name: str, case: Case, grammar: Grammar) -> tuple[str, str]:
    """Format and delimiter of the input file ``name`` of ``case``.

    The format is that of the file-typed flag value or positional that names the file in
    ``case.args``.  When no such argument is found it is inferred from the file extension,
    and it is ``lines`` when the extension does not tell either.
    """
    for arg, role in zip(case.args, _classify(case.args, grammar), strict=True):
        spec = role.spec
        known = spec is not None and spec.format in CONTENT_FORMATS and spec.format != "none"
        if spec is not None and known and spec.kind == "file" and arg[len(role.prefix) :] == name:
            return spec.format, spec.delimiter or ","
    suffix = _suffix(name)
    return _SUFFIX_FORMATS.get(suffix, "lines"), "\t" if suffix == ".tsv" else ","


def _number_value(spec: ValueSpec, rng: random.Random) -> str:
    """An int or float value: mostly small ones within the bounds (0..20 by default), often a
    bound or 0, 1 or 2, and 8 % of the time out of range or not a number."""
    integral = spec.kind == "int"
    high = spec.max if spec.max is not None and math.isfinite(spec.max) else None
    low = spec.min if spec.min is not None and math.isfinite(spec.min) else None
    if low is None:
        low = 0.0 if high is None else min(0.0, high)
    high = low + 20 if high is None else max(low, high)
    if integral:
        low, high = math.ceil(low), max(math.ceil(low), math.floor(high))
    roll = rng.random()
    if roll < 0.08:
        odd = "1.5" if integral else "1,5"
        return rng.choice(("-1", _plain(high + 1), "99999", "abc", "", odd, "0x10"))
    if roll < 0.3:
        return _plain(rng.choice([low, high, *(edge for edge in (0, 1, 2) if low <= edge <= high)]))
    near = min(max(low, 0), high)  # the valid value closest to zero: where "small" starts
    bottom, top = (low, high) if roll < 0.42 else (near, min(high, near + 20))
    if integral:
        return str(rng.randint(int(bottom), int(top)))
    return _plain(min(max(round(rng.uniform(bottom, top), rng.randint(0, 2)), low), high))


def _scalar_value(spec: ValueSpec, grammar: Grammar, rng: random.Random) -> str:
    """A value of any kind but ``file``; see :func:`generate_case` for the mix."""
    if spec.kind in ("int", "float"):
        return _number_value(spec, rng)
    roll = rng.random()
    if spec.kind == "char":
        chars = spec.chars or ",;:|\t =/"
        if roll < 0.09:
            return "" if roll < 0.03 else rng.choice(chars) + rng.choice(chars)
        return rng.choice(chars)
    if spec.kind == "choice" and spec.choices:
        pick = rng.choice(spec.choices)
        if roll < 0.06:
            return rng.choice(("bogus", "", pick.swapcase(), f"{pick}x", pick[:-1]))
        return pick
    tokens = spec.examples or grammar.words or _WORDS
    if roll < 0.03:
        return ""
    return _garble(rng.choice(tokens), rng, tokens) if roll < 0.33 else rng.choice(tokens)


class _Draft:
    """Arguments and input files of a case being built or edited."""

    def __init__(self, grammar: Grammar, rng: random.Random, case: Case | None = None) -> None:
        self.grammar = grammar
        self.rng = rng
        self.args = list(case.args) if case is not None else []
        self.files = dict(case.files) if case is not None else {}
        self.taken = _mentions(self.args) | set(self.files)  # file names already in use
        self.implicit = set(self.files) - _mentions(self.args)  # files no argument ever named
        self.fed = False  # whether an input file was passed as an operand

    def fresh(self, stem: str, suffix: str, number: int = 0) -> str:
        """An unused file name: stem.ext, stem2.ext, ... (counting from ``number`` if given)."""
        while True:
            name = f"{stem}{number or ''}{suffix}"
            if name not in self.taken:
                self.taken.add(name)
                return name
            number = max(number, 1) + 1

    def value(self, spec: ValueSpec, operand: bool = False) -> str:
        """A value of the spec's kind.  A file value is a fresh output name or the name of a
        newly created input file; 4 % of the input files are deliberately not created."""
        if spec.kind != "file":
            return _scalar_value(spec, self.grammar, self.rng)
        stem, suffix = _FILE_NAMES.get(spec.format, ("in", ".txt"))
        if spec.role == "output":
            return self.fresh("out", suffix)
        self.fed = self.fed or operand
        if self.rng.random() < 0.04:
            return self.fresh("missing", suffix)
        name = self.fresh(stem, suffix, 1 if stem == "in" else 0)
        self.files[name] = generate_content(spec.format, self.grammar, self.rng, spec.delimiter)
        return name

    def flag(self, flag: FlagSpec, value: str | None = None, name: str = "") -> list[str]:
        """Spell an option: ``--name=value`` or ``--name value`` evenly, ``-k value`` mostly
        and ``-kvalue`` sometimes.  The spelling and the value are drawn unless given."""
        rng = self.rng
        name = name or rng.choice(flag.names)
        if flag.value is None:
            return [name]
        if value is None:
            value = self.value(flag.value)
        if name.startswith("--"):
            return [f"{name}={value}"] if rng.random() < 0.5 else [name, value]
        return [name + value] if len(name) == 2 and value and rng.random() < 0.2 else [name, value]

    def case(self, stdin: bytes) -> Case:
        """The finished case; a file whose last naming argument is gone is left out."""
        named = _mentions(self.args)
        files = [
            (name, self.files[name])
            for name in sorted(self.files)
            if name in named or name in self.implicit
        ]
        return Case(tuple(arg.replace("\0", "") for arg in self.args), stdin, tuple(files))


def generate_case(grammar: Grammar, rng: random.Random) -> Case:
    """A fresh test input for the command described by ``grammar``.

    Flags: 0-3 distinct ones (mostly 0-2, occasionally 4-5), each under one of its names and
    with a value of its kind; a flag marked required is added in 95 % of the cases.
    Positionals: a count within each one's bounds.  File values name an input file created
    with content of the value's format, or a fresh output name.
    Stdin gets content of ``grammar.stdin_format`` in most cases without an input file
    operand and in 20 % of those with one.

    Values: ``int`` and ``float`` are mostly small and in range, often a bound, 8 % invalid;
    ``char`` comes from the candidates, occasionally doubled or empty; ``choice`` is 6 % not
    a choice; ``string`` comes from the examples or the vocabulary, 30 % garbled and 3 %
    empty.  To reach usage errors, 5 % of the cases have one operand too many or a required
    one missing, 4 % of the input files do not exist, and about 3 % of the cases each have an
    unknown flag, a flag without its value at the end, one flag twice with different values,
    or ``--`` before the operands.
    """
    draft = _Draft(grammar, rng)
    flags = [flag for flag in grammar.flags if flag.names]
    valued = [(flag, flag.value) for flag in flags if flag.value is not None]
    wanted = rng.choices(range(6), weights=(26, 32, 23, 11, 5, 3))[0]
    chosen = rng.sample(flags, min(wanted, len(flags)))
    for flag in flags:  # a required option is there in 95 % of the cases
        if flag.required and flag not in chosen and rng.random() < 0.95:
            chosen.insert(rng.randint(0, len(chosen)), flag)
    groups = [draft.flag(flag) for flag in chosen]
    if valued and rng.random() < 0.03:  # one flag twice with different values
        flag, spec = rng.choice(valued)
        first = second = draft.value(spec)
        for _ in range(5):
            if second != first:
                break
            second = draft.value(spec)
        groups += [draft.flag(flag, first), draft.flag(flag, second)]
    unknown = [name for name in ("--bogus", "-Z") if all(name not in flag.names for flag in flags)]
    if unknown and rng.random() < 0.03:
        groups.insert(rng.randint(0, len(groups)), [rng.choice(unknown)])

    counts = []
    for positional in grammar.positionals:
        low = max(positional.min, 0)
        spread = min(max(positional.max, low), low + 3) - low
        counts.append(low + rng.choices(range(spread + 1), weights=(4, 3, 2, 1)[: spread + 1])[0])
    if counts and rng.random() < 0.05:  # break the usage: a required operand missing or one extra
        index = rng.randrange(len(counts))
        low = max(grammar.positionals[index].min, 0)
        high = max(grammar.positionals[index].max, low)
        if low and (high > 8 or rng.random() < 0.5):
            counts[index] = low - 1
        elif high <= 8:
            counts[index] = high + 1
    operands = [
        draft.value(positional.value, operand=True)
        for positional, count in zip(grammar.positionals, counts, strict=True)
        for _ in range(count)
    ]
    dashes = ["--"] if rng.random() < 0.03 else []
    tail = []
    if valued and rng.random() < 0.03:  # a flag without its value at the very end
        tail = [rng.choice(rng.choice(valued)[0].names)]
    draft.args = [*(arg for group in groups for arg in group), *dashes, *operands, *tail]

    stdin = b""
    if grammar.stdin_format != "none" and rng.random() < (0.2 if draft.fed else 0.9):
        stdin = generate_content(grammar.stdin_format, grammar, rng, grammar.stdin_delimiter)
    return draft.case(stdin)


def _mutate_args(
    case: Case, grammar: Grammar, rng: random.Random, others: Sequence[Case] = ()
) -> Case:
    """Apply one argument operator: add a flag, give a flag or operand a fresh value, respell
    a flag or replace it by another, remove, duplicate or swap arguments, add or drop an
    operand, or point a file argument at a missing file.  Files follow the arguments: a new
    file operand creates its file, and a file that is no longer named is dropped.  ``others``
    is accepted so that both mutation steps share one signature; it is not used here."""
    draft = _Draft(grammar, rng, case)
    args = draft.args
    roles = _classify(args, grammar)
    flags = [flag for flag in grammar.flags if flag.names]
    options = [
        (index, role.flag)
        for index, role in enumerate(roles)
        if role.flag is not None and role.kind != "value"
    ]
    values = [(index, role.spec) for index, role in enumerate(roles) if role.spec is not None]
    operands = [index for index, role in enumerate(roles) if role.kind == "operand"]
    paths = [
        index for index, role in enumerate(roles) if args[index][len(role.prefix) :] in draft.files
    ]
    gaps = [  # where arguments can be inserted: not between a flag and its value
        index
        for index in range(len(args) + 1)
        if index == len(args) or roles[index].kind != "value"
    ]
    apart = [  # whether the argument is a flag followed by its value
        role.kind == "flag" and index + 1 < len(args) and roles[index + 1].kind == "value"
        for index, role in enumerate(roles)
    ]
    first = next((i for i, arg in enumerate(args) if i in operands or arg == "--"), len(args))
    at = rng.randrange(len(args)) if args else 0
    for way in rng.sample(_ARGUMENT_EDITS, len(_ARGUMENT_EDITS)):  # the first that applies
        if way == "add flag" and flags:
            gap = rng.choice([gap for gap in gaps if gap <= first])
            args[gap:gap] = draft.flag(rng.choice(flags))
        elif way == "revalue" and values:
            index, spec = rng.choice(values)
            args[index] = roles[index].prefix + draft.value(spec)
        elif way == "respell" and options:
            index, flag = rng.choice(options)
            prefix = roles[index].prefix
            value = args[index + 1] if apart[index] else args[index][len(prefix) :] or None
            names = [name for name in flag.names if name != (prefix.rstrip("=") or args[index])]
            rivals = [other for other in flags if other is not flag]
            if names and (not rivals or rng.random() < 0.5):
                name = rng.choice(names)
                group = [name] if value is None else draft.flag(flag, value, name)
            elif rivals:
                group = draft.flag(rng.choice(rivals))
            else:
                continue
            args[index : index + 1 + apart[index]] = group
        elif way == "remove" and args:
            del args[at]
        elif way == "add operand" and grammar.positionals:
            gap = rng.choice([gap for gap in gaps if gap >= min([*operands, len(args)])])
            args.insert(gap, draft.value(rng.choice(grammar.positionals).value, operand=True))
        elif way == "drop operand" and operands:
            del args[rng.choice(operands)]
        elif way == "duplicate" and args:
            gap = rng.choice(gaps)
            args[gap:gap] = args[at : at + 1 + apart[at]]
        elif way == "swap" and len(args) > 1:
            other = (at + rng.randrange(1, len(args))) % len(args)
            args[at], args[other] = args[other], args[at]
        elif way == "missing file" and paths:
            index = rng.choice(paths)
            prefix = roles[index].prefix
            suffix = _suffix(args[index][len(prefix) :]) or ".txt"
            args[index] = prefix + draft.fresh("missing", suffix)
        else:
            continue
        break
    return draft.case(case.stdin)


def _mutate_data(case: Case, grammar: Grammar, rng: random.Random, others: Sequence[Case]) -> Case:
    """Apply one content operator to stdin or to one input file, chosen among those that are
    not empty; when all are empty, create content where the format allows it."""
    targets = [name for name, content in (("", case.stdin), *case.files) if content]
    if not targets:
        targets = [name for name, _ in case.files]
        if grammar.stdin_format != "none":
            targets.append("")
    if not targets:
        return case
    target = rng.choice(targets)  # "" stands for stdin
    if not target:
        fmt, delimiter = grammar.stdin_format, grammar.stdin_delimiter
        stdin = _mutate_content(case.stdin, fmt, delimiter, grammar, rng, others)
        return Case(case.args, stdin, case.files)
    files = dict(case.files)
    fmt, delimiter = content_format_for(target, case, grammar)
    files[target] = _mutate_content(files[target], fmt, delimiter, grammar, rng, others)
    return Case(case.args, case.stdin, tuple(files.items()))


def mutate_case(
    case: Case, grammar: Grammar, rng: random.Random, others: Sequence[Case] = ()
) -> Case:
    """A new test input derived from ``case`` by 1-3 stacked mutations (1 most likely).

    Each mutation edits either the arguments (see :func:`_mutate_args`) or the content of
    stdin or of one input file, in the content's format (see :func:`content_format_for`):

    * ``lines`` and ``text``: delete, duplicate, swap, reverse or shuffle lines; insert a
      blank or a vocabulary line; change the case of a line or pad it with blanks; replace a
      number by a boundary value; insert a non-ASCII or control character; splice in lines
      from one of ``others``; toggle the final newline; switch to CRLF; rarely, append a very
      long line or repeat the content until it is large.
    * ``delimited`` and ``csv``: the same, plus field and column operators.
    * ``kv``: the same, plus operators on the key, the value and the ``=``.
    * ``json``: operators on the parsed tree, written back in a new layout, or a syntax
      error; content that does not parse is treated as lines.

    The result differs from ``case`` whenever a mutation can be found in 9 attempts, and no
    content in it exceeds ``MAX_CONTENT`` bytes (longer content is cut at a line boundary).
    """
    result = case
    for _ in range(9):  # the first attempt and up to 8 retries
        result = case
        for _ in range(rng.choices((1, 2, 3), weights=(70, 22, 8))[0]):
            steps = (_mutate_args, _mutate_data) if rng.random() < 0.45 else (_mutate_data,)
            before = result
            for step in (*steps, _mutate_args):  # whichever kind applies to this case
                result = step(result, grammar, rng, others)
                if result != before:
                    break
        if result != case:
            break
    files = tuple((name, _cap(content)) for name, content in result.files)
    return Case(result.args, _cap(result.stdin), files)

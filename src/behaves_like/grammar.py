"""Input grammar: what a command accepts, as far as the tool could find out.

The grammar is assembled from three sources, in decreasing order of trust: an optional spec
file written by a person (see docs/SPEC.md), the reference command's own help text, and seed
inputs.  The generator (:mod:`behaves_like.generate`) only ever reads a :class:`Grammar`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from behaves_like.model import Case

CONTENT_FORMATS = ("none", "text", "lines", "delimited", "csv", "json", "kv")
VALUE_KINDS = ("int", "float", "string", "char", "choice", "file")


@dataclass(frozen=True)
class ValueSpec:
    """Type of a flag value or positional argument."""

    kind: str = "string"  # one of VALUE_KINDS
    choices: tuple[str, ...] = ()  # for kind == "choice"
    examples: tuple[str, ...] = ()  # example values to draw from and mutate
    min: float | None = None  # bounds for int / float
    max: float | None = None
    chars: str = ""  # candidate characters for kind == "char"
    role: str = "input"  # for files: "input" (generator creates it) or "output"
    format: str = "lines"  # content format of generated input files (CONTENT_FORMATS)
    delimiter: str = ","  # delimiter for "delimited" / "csv" file content

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.choices:
            out["choices"] = list(self.choices)
        if self.examples:
            out["examples"] = list(self.examples)
        if self.min is not None:
            out["min"] = self.min
        if self.max is not None:
            out["max"] = self.max
        if self.chars:
            out["chars"] = self.chars
        if self.kind == "file":
            out["role"] = self.role
            out["format"] = self.format
        return out


@dataclass(frozen=True)
class FlagSpec:
    """One option: all of its spellings and, unless it is a switch, the type of its value."""

    names: tuple[str, ...]
    value: ValueSpec | None = None  # None means a boolean switch
    source: str = "spec"  # "spec" | "help" | "seed"
    required: bool = False  # the command cannot do its job without this option

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"names": list(self.names), "source": self.source}
        if self.value is not None:
            out["value"] = self.value.to_json()
        if self.required:
            out["required"] = True
        return out


@dataclass(frozen=True)
class PositionalSpec:
    """One positional argument and how many times it may be given."""

    name: str
    value: ValueSpec
    min: int = 0
    max: int = 1
    source: str = "spec"

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value.to_json(),
            "min": self.min,
            "max": self.max,
            "source": self.source,
        }


@dataclass(frozen=True)
class Grammar:
    """Everything the generator knows about the command's interface."""

    flags: tuple[FlagSpec, ...] = ()
    positionals: tuple[PositionalSpec, ...] = ()
    stdin_format: str = "lines"  # one of CONTENT_FORMATS
    stdin_delimiter: str = ","
    words: tuple[str, ...] = ()  # vocabulary for generated text and string values
    lines: tuple[str, ...] = ()  # whole example lines for line-oriented content
    env: tuple[tuple[str, str], ...] = ()  # extra environment variables for every run
    seeds: tuple[Case, ...] = ()  # seed inputs (spec examples and seed directory)
    notes: tuple[str, ...] = ()  # where each part came from, for the report

    def to_json(self) -> dict[str, Any]:
        return {
            "flags": [f.to_json() for f in self.flags],
            "positionals": [p.to_json() for p in self.positionals],
            "stdin": {"format": self.stdin_format, "delimiter": self.stdin_delimiter},
            "words": list(self.words),
            "lines": list(self.lines),
            "env": dict(self.env),
            "seeds": len(self.seeds),
            "notes": list(self.notes),
        }

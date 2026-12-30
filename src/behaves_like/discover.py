"""Interface discovery: build the input grammar from a spec file, help text and seeds.

Three sources, in decreasing order of trust: a spec file written by a person
(docs/SPEC.md), the reference command's own ``--help`` output, and seed inputs.  Nothing here
looks inside the program: the help text is obtained by running the command, like any other
observation.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from behaves_like.grammar import (
    CONTENT_FORMATS,
    VALUE_KINDS,
    FlagSpec,
    Grammar,
    PositionalSpec,
    ValueSpec,
)
from behaves_like.model import Case, RunConfig, text_of
from behaves_like.runner import run_case

SPEC_VERSION = 1
_TOP_KEYS = {"version", "help", "stdin", "flag", "positional", "tokens", "env", "example"}
_VALUE_KEYS = {"value", "choices", "examples", "chars", "role", "format", "delimiter"}
_FLAG_KEYS = _VALUE_KEYS | {"names", "min", "max", "required"}
_POSITIONAL_KEYS = _VALUE_KEYS | {"name", "min", "max", "value_min", "value_max"}
_IGNORED_FLAGS = {"-h", "--help", "--version", "-V"}
_INT_NAMES = {
    *("N", "NUM", "NUMBER", "COUNT", "WIDTH", "INDENT", "PRECISION", "COLS", "LINES", "BYTES"),
    *("INT", "INTEGER", "SIZE", "LEN", "LENGTH", "DEPTH", "LIMIT", "BASE", "DIGITS", "K"),
}
_FLOAT_NAMES = {"FLOAT", "RATIO", "RATE", "FRACTION"}
_FILE_NAMES = {"FILE", "PATH", "FILENAME", "INPUT", "INFILE", "OUTPUT", "OUTFILE", "OUT"}
_CHAR_NAMES = {"CHAR", "DELIM", "DELIMITER", "SEP", "SEPARATOR", "C"}
_OUTPUT_HINTS = {"-o", "--output", "--out", "--outfile", "OUTPUT", "OUTFILE", "OUT"}
_PLACEHOLDERS = {"OPTION", "OPTIONS", "FLAG", "FLAGS", "ARG", "ARGS", "ARGUMENTS"}


class SpecError(ValueError):
    """A spec file or seed file that cannot be used, with the file name and the reason."""


# --------------------------------------------------------------------------- spec files


def _read_spec(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SpecError(f"{path}: cannot read spec ({exc.strerror})") from exc
    try:
        data = json.loads(raw) if path.suffix == ".json" else tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        kind = "JSON" if path.suffix == ".json" else "TOML"
        raise SpecError(f"{path}: not valid {kind}: {exc}") from exc
    if not isinstance(data, dict):
        raise SpecError(f"{path}: a spec must be a table of settings")
    return data


def _check_keys(path: Path, where: str, table: Any, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise SpecError(f"{path}: {where} must be a table")
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise SpecError(f"{path}: {where} has unknown key(s): {', '.join(unknown)}")
    return table


def _strings(path: Path, where: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SpecError(f"{path}: {where} must be a list of strings")
    return tuple(value)


def _number(path: Path, where: str, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SpecError(f"{path}: {where} must be a number")
    return float(value)


def _value_spec(
    path: Path, where: str, table: dict[str, Any], low: Any, high: Any, default_kind: str | None
) -> ValueSpec | None:
    kind = table.get("value", default_kind)
    if kind is None:
        extra = sorted((set(table) & _VALUE_KEYS) | ({"min", "max"} & set(table)))
        if extra:
            raise SpecError(f"{path}: {where} is a switch (no value) but sets {', '.join(extra)}")
        return None
    if kind not in VALUE_KINDS:
        raise SpecError(f"{path}: {where} value must be one of {', '.join(VALUE_KINDS)}")
    choices = _strings(path, f"{where} choices", table.get("choices", []))
    if kind == "choice" and not choices:
        raise SpecError(f"{path}: {where} has value choice but no choices")
    fmt = table.get("format", "lines")
    if fmt not in CONTENT_FORMATS or fmt == "none":
        formats = ", ".join(f for f in CONTENT_FORMATS if f != "none")
        raise SpecError(f"{path}: {where} format must be one of {formats}")
    role = table.get("role", "input")
    if role not in ("input", "output"):
        raise SpecError(f"{path}: {where} role must be input or output")
    chars = table.get("chars", "")
    delimiter = table.get("delimiter", "\t" if fmt == "delimited" else ",")
    if not isinstance(chars, str) or not isinstance(delimiter, str) or not delimiter:
        raise SpecError(f"{path}: {where} chars and delimiter must be strings")
    minimum, maximum = _number(path, f"{where} min", low), _number(path, f"{where} max", high)
    if minimum is not None and maximum is not None and minimum > maximum:
        raise SpecError(f"{path}: {where} has min greater than max")
    return ValueSpec(
        kind=kind,
        choices=choices,
        examples=_strings(path, f"{where} examples", table.get("examples", [])),
        min=minimum,
        max=maximum,
        chars=chars,
        role=role,
        format=fmt,
        delimiter=delimiter,
    )


def _example(path: Path, where: str, table: Any) -> Case:
    _check_keys(path, where, table, {"args", "stdin", "files"})
    try:
        return Case.from_json(table)
    except (ValueError, TypeError) as exc:
        raise SpecError(f"{path}: {where}: {exc}") from exc


def load_spec(path: Path) -> Grammar:
    """Parse a spec file (TOML, or JSON when the name ends in ``.json``) into a grammar."""
    data = _check_keys(path, "spec", _read_spec(path), _TOP_KEYS)
    if data.get("version") != SPEC_VERSION:
        raise SpecError(f"{path}: version must be {SPEC_VERSION}")
    if not isinstance(data.get("help", True), bool):
        raise SpecError(f"{path}: help must be true or false")
    stdin = _check_keys(path, "[stdin]", data.get("stdin", {}), {"format", "delimiter"})
    stdin_format = stdin.get("format", "lines")
    if stdin_format not in CONTENT_FORMATS:
        raise SpecError(f"{path}: [stdin] format must be one of {', '.join(CONTENT_FORMATS)}")
    stdin_delimiter = stdin.get("delimiter", "\t" if stdin_format == "delimited" else ",")
    if not isinstance(stdin_delimiter, str) or not stdin_delimiter:
        raise SpecError(f"{path}: [stdin] delimiter must be a non-empty string")

    flags: list[FlagSpec] = []
    taken: set[str] = set()
    entries = data.get("flag", [])
    if not isinstance(entries, list):
        raise SpecError(f"{path}: flag must be an array of tables ([[flag]])")
    for index, entry in enumerate(entries, start=1):
        where = f"flag {index}"
        table = _check_keys(path, where, entry, _FLAG_KEYS)
        names = _strings(path, f"{where} names", table.get("names"))
        if not names or any(not name.startswith("-") or len(name) < 2 for name in names):
            raise SpecError(f"{path}: {where} names must be option spellings such as -n or --num")
        if taken & set(names):
            raise SpecError(f"{path}: {where} repeats {', '.join(sorted(taken & set(names)))}")
        taken.update(names)
        required = table.get("required", False)
        if not isinstance(required, bool):
            raise SpecError(f"{path}: {where} required must be true or false")
        value_table = {key: item for key, item in table.items() if key != "required"}
        value = _value_spec(path, where, value_table, table.get("min"), table.get("max"), None)
        flags.append(FlagSpec(names, value, "spec", required))

    positionals: list[PositionalSpec] = []
    entries = data.get("positional", [])
    if not isinstance(entries, list):
        raise SpecError(f"{path}: positional must be an array of tables ([[positional]])")
    for index, entry in enumerate(entries, start=1):
        where = f"positional {index}"
        table = _check_keys(path, where, entry, _POSITIONAL_KEYS)
        name = table.get("name", f"ARG{index}")
        low, high = table.get("min", 0), table.get("max", 1)
        if not isinstance(name, str) or not name:
            raise SpecError(f"{path}: {where} name must be a non-empty string")
        counts_ok = all(isinstance(n, int) and not isinstance(n, bool) for n in (low, high))
        if not counts_ok or not 0 <= low <= high:
            raise SpecError(f"{path}: {where} needs integers 0 <= min <= max (how often it occurs)")
        value = _value_spec(
            path, where, table, table.get("value_min"), table.get("value_max"), "string"
        )
        assert value is not None
        positionals.append(PositionalSpec(name, value, low, high, "spec"))

    tokens = _check_keys(path, "[tokens]", data.get("tokens", {}), {"words", "lines"})
    lines = _strings(path, "[tokens] lines", tokens.get("lines", []))
    if any("\n" in line for line in lines):
        raise SpecError(f"{path}: [tokens] lines must not contain line breaks")
    env = _check_keys(path, "[env]", data.get("env", {}), set(data.get("env", {})))
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise SpecError(f"{path}: [env] values must be strings")
    examples = data.get("example", [])
    if not isinstance(examples, list):
        raise SpecError(f"{path}: example must be an array of tables ([[example]])")
    return Grammar(
        flags=tuple(flags),
        positionals=tuple(positionals),
        stdin_format=stdin_format,
        stdin_delimiter=stdin_delimiter,
        words=_strings(path, "[tokens] words", tokens.get("words", [])),
        lines=lines,
        env=tuple(sorted(env.items())),
        seeds=tuple(_example(path, f"example {i}", e) for i, e in enumerate(examples, start=1)),
        notes=(
            f"spec: {len(flags)} flag(s), {len(positionals)} positional(s), "
            f"stdin format {stdin_format}",
        ),
    )


def spec_wants_help(path: Path) -> bool:
    """The spec's ``help`` key: whether the reference's help text should be merged in."""
    return bool(_read_spec(path).get("help", True))


# --------------------------------------------------------------------------- help text

_OPTION = re.compile(
    r"""(?P<name>--?[A-Za-z0-9?][\w-]*)
        (?: \[=(?P<optional>[^\]\s]+)\]
          | =(?P<joined>\{[^}]*\}|<[^>]+>|[^\s,\]]+)
          | [ ](?P<spaced>\{[^}]*\}|<[^>]+>|[A-Z][A-Z0-9_]*(?![a-z])|[a-z0-9_]+(?:\|[a-z0-9_]+)+)
        )?""",
    re.VERBOSE,
)
_USAGE = re.compile(r"^[ \t]*usage:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
_OPERAND = re.compile(
    r"""\[(?P<optional><?[A-Za-z_][\w-]*>?)(?P<inner>[ ]?\.\.\.)?\](?P<outer>\.\.\.)?
      | (?P<required><?[A-Za-z_][\w-]*>?)(?P<many>\.\.\.)?""",
    re.VERBOSE,
)
_DEFAULT_NUMBER = re.compile(r"default[:=]?\s*-?\d+\b", re.IGNORECASE)


def _kind_of(metavar: str, names: Sequence[str] = (), description: str = "") -> ValueSpec:
    """Value type suggested by a metavar such as N, FILE, {a,b} or minimal|all."""
    text = metavar.strip()
    if text.startswith("{") and text.endswith("}"):
        return ValueSpec("choice", choices=tuple(c.strip() for c in text[1:-1].split(",") if c))
    if "|" in text:
        return ValueSpec("choice", choices=tuple(c for c in text.strip("<>").split("|") if c))
    label = text.strip("<>").upper().replace("-", "_")
    last = label.rsplit("_", 1)[-1]
    if label in _INT_NAMES or last in _INT_NAMES:
        return ValueSpec("int")
    if label in _FLOAT_NAMES or last in _FLOAT_NAMES:
        return ValueSpec("float")
    if label in _FILE_NAMES or last in _FILE_NAMES or label.endswith("FILE"):
        output = bool(_OUTPUT_HINTS & {label, last, *names})
        return ValueSpec("file", role="output" if output else "input")
    if label in _CHAR_NAMES or last in _CHAR_NAMES:
        return ValueSpec("char")
    if _DEFAULT_NUMBER.search(description):
        return ValueSpec("int")
    return ValueSpec("string")


def _options_in(text: str, description: str = "") -> FlagSpec | None:
    """One option with all its spellings from text like ``-k N, --key N`` or ``--sep=CHAR``."""
    names: list[str] = []
    metavar: str | None = None
    position = 0
    while True:
        match = _OPTION.match(text, position)
        if match is None:
            break
        names.append(match.group("name"))
        metavar = (
            metavar or match.group("optional") or match.group("joined") or match.group("spaced")
        )
        position = match.end()
        separator = re.match(r"\s*[,|]\s*", text[position:])
        if separator is None:
            break
        position += separator.end()
    names = [name for name in dict.fromkeys(names) if name not in _IGNORED_FLAGS]
    if not names:
        return None
    value = _kind_of(metavar, names, description) if metavar else None
    return FlagSpec(tuple(names), value, "help")


def _usage_text(text: str) -> str:
    """The usage synopsis with wrapped continuation lines joined ("" when there is none)."""
    match = _USAGE.search(text)
    if match is None:
        return ""
    parts = [match.group(1).strip()]
    for line in text[match.end() :].split("\n")[1:]:
        if not line.strip() or not line[:1].isspace():
            break
        parts.append(line.strip())
    return " ".join(part for part in parts if part)


def _positionals_in(usage: str) -> list[PositionalSpec]:
    """Positional arguments named in a usage synopsis, with how often each may be given."""
    words = usage.split()
    skip = 1 + (len(words) > 1 and words[1].endswith(".py"))
    body = " ".join(words[skip:])
    body = re.sub(r"\[\s*-[^\]]*\]", " ", body)  # optional flags: [-n], [-k N], [--mode {a,b}]
    body = re.sub(r"(?<![\w\[<])-{1,2}[\w-]+(?:[= ](?:[A-Z][A-Z0-9_]*|<[^>]+>))?", " ", body)
    found: dict[str, PositionalSpec] = {}
    for match in _OPERAND.finditer(body):
        raw = match.group("optional") or match.group("required")
        name = raw.strip("<>")
        if name.upper() in _PLACEHOLDERS or not (name.isupper() or raw.startswith("<")):
            continue
        if match.group("optional"):
            low, high = 0, 3 if match.group("inner") or match.group("outer") else 1
        else:
            low, high = 1, 3 if match.group("many") else 1
        if name in found:  # "FILE [FILE ...]": the same operand again widens the count
            low, high = found[name].min + low, max(found[name].max, high, found[name].min + high)
            high = min(high, 3)
        found[name] = PositionalSpec(name, _kind_of(name), min(low, high), high, "help")
    return list(found.values())


def parse_help(text: str) -> Grammar:
    """Flags and positionals found in help or usage text; an empty grammar when none are.

    Understands argparse output and hand-written GNU-style help: a ``usage:`` synopsis
    (wrapped lines are joined) and option lines such as ``-k N, --key N``, ``-f, --fields=LIST``,
    ``--mode {a,b}`` and ``--quote minimal|all``.  Never raises.
    """
    try:
        return _parse_help(text)
    except (ValueError, IndexError, re.error, RecursionError):  # pragma: no cover - defensive
        return Grammar(notes=("help: could not be parsed",))


def _parse_help(text: str) -> Grammar:
    flags: dict[str, FlagSpec] = {}

    def add(flag: FlagSpec | None) -> None:
        if flag is None:
            return
        for name in flag.names:
            known = flags.get(name)
            if known is not None:  # merge spellings; a typed value beats none
                names = tuple(dict.fromkeys((*known.names, *flag.names)))
                flag = FlagSpec(names, known.value or flag.value, "help")
        for name in flag.names:
            flags[name] = flag

    for line in text.split("\n"):
        stripped = line.strip()
        if line[:1].isspace() and stripped.startswith("-"):
            parts = re.split(r"\s{2,}", stripped, maxsplit=1)
            spec, description = parts[0], parts[1] if len(parts) > 1 else ""
            add(_options_in(spec, description))
    usage = _usage_text(text)
    for group in re.findall(r"\[\s*(-[^\]]*)\]", usage):
        for alternative in group.split(" | "):
            add(_options_in(alternative.strip()))
    unique = list(dict.fromkeys(flags.values()))
    positionals = _positionals_in(usage) if usage else []
    note = f"help: {len(unique)} flag(s), {len(positionals)} positional(s)"
    if not unique and not positionals:
        note = "help: nothing recognizable"
    return Grammar(flags=tuple(unique), positionals=tuple(positionals), notes=(note,))


def fetch_help(command: str, config: RunConfig) -> str:
    """The reference's help text: ``--help`` first, then ``-h``; "" when neither gives any."""
    for flag in ("--help", "-h"):
        obs = run_case(command, Case(args=(flag,)), config, label="help")
        if obs.timed_out:
            continue
        text = text_of(obs.stdout) or text_of(obs.stderr)
        if text.strip() and (obs.exit_code == 0 or "usage" in text.lower()):
            return text
    return ""


# --------------------------------------------------------------------------- seeds


def load_seeds(directory: Path) -> tuple[Case, ...]:
    """Seed inputs from a directory, in file-name order.

    ``*.case.json`` files hold a whole case (``args``, ``stdin``, ``files``); every other
    regular file is a stdin-only seed.
    """
    if not directory.is_dir():
        raise SpecError(f"{directory}: seed directory not found")
    cases: list[Case] = []
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.name.endswith(".case.json"):
            try:
                data = json.loads(path.read_text())
                if not isinstance(data, dict):
                    raise ValueError("expected a JSON object")
                cases.append(Case.from_json(data))
            except (ValueError, TypeError) as exc:
                raise SpecError(f"{path}: not a valid case file: {exc}") from exc
        else:
            cases.append(Case(stdin=path.read_bytes()))
    return tuple(cases)


def infer_content_format(samples: Sequence[bytes]) -> tuple[str, str]:
    """Guess ``(format, delimiter)`` of text content from samples of it.

    JSON when every non-empty sample parses and starts with ``{`` or ``[``; delimited fields
    when one of ``,`` TAB ``;`` ``|`` occurs the same number of times (at least once) on
    most lines (``csv`` for the comma, ``delimited`` otherwise); ``kv`` when most non-blank
    lines look like ``key=value``; otherwise ``lines``.
    """
    texts = [text_of(sample) for sample in samples if sample.strip()]
    if not texts:
        return ("lines", ",")
    if all(text.lstrip()[:1] in ("{", "[") for text in texts):
        try:
            for text in texts:
                json.loads(text)
            return ("json", ",")
        except ValueError:
            pass
    lines = [line for text in texts for line in text.split("\n") if line.strip()]
    for delimiter in (",", "\t", ";", "|"):
        counts = [line.count(delimiter) for line in lines]
        common = max(set(counts), key=counts.count)
        if common >= 1 and counts.count(common) >= 0.8 * len(counts):
            return ("csv" if delimiter == "," else "delimited", delimiter)
    pairs = sum(1 for line in lines if re.match(r"\s*[\w.-]+\s*=", line))
    if pairs >= 0.6 * len(lines):
        return ("kv", ",")
    return ("lines", ",")


def _harvest_words(seeds: Sequence[Case], limit: int = 40) -> list[str]:
    words: dict[str, None] = {}
    for case in seeds:
        sources = [case.stdin, *(content for _, content in case.files)]
        texts = [text_of(source[:4096]) for source in sources]
        texts += [arg for arg in case.args if not arg.startswith("-")]
        for text in texts:
            for token in re.split(r"[\s,;=:|]+", text):
                if 1 <= len(token) <= 24:
                    words.setdefault(token)
                if len(words) >= limit:
                    return list(words)
    return list(words)


def _seed_flags(seeds: Sequence[Case], known: set[str]) -> list[FlagSpec]:
    """Options that occur in seed arguments but in neither the spec nor the help text."""
    found: dict[str, FlagSpec] = {}
    for case in seeds:
        for arg in case.args:
            if arg == "--":
                break
            if not arg.startswith("-") or len(arg) < 2 or re.fullmatch(r"-\d+(\.\d+)?", arg):
                continue
            name, joined, value = arg.partition("=")
            if name in known or name in found or name in _IGNORED_FLAGS:
                continue
            spec = (
                ValueSpec("string", examples=(value,)) if joined and name.startswith("--") else None
            )
            found[name] = FlagSpec((name,), spec, "seed")
    return list(found.values())


def build_grammar(
    command: str,
    spec: Path | None,
    seeds: Path | None,
    config: RunConfig,
    *,
    use_help: bool = True,
) -> Grammar:
    """Merge spec, help text and seeds into one grammar (precedence: spec, help, seeds)."""
    from_spec = load_spec(spec) if spec is not None else Grammar()
    notes = list(from_spec.notes)
    from_help = Grammar()
    if use_help and (spec is None or spec_wants_help(spec)):
        from_help = parse_help(fetch_help(command, config))
        notes.extend(from_help.notes)
    seed_cases = load_seeds(seeds) if seeds is not None else ()
    all_seeds = list({case.key(): case for case in (*from_spec.seeds, *seed_cases)}.values())

    flags = list(from_spec.flags)
    merged = 0
    for flag in from_help.flags:
        owner = next((i for i, f in enumerate(flags) if set(f.names) & set(flag.names)), None)
        if owner is None:
            flags.append(flag)
        else:  # the spec entry wins; it only gains spellings the help text adds
            names = tuple(dict.fromkeys((*flags[owner].names, *flag.names)))
            flags[owner] = replace(flags[owner], names=names)
            merged += 1
    if merged:
        notes.append(f"help: {merged} flag(s) merged into spec entries")
    known = {name for flag in flags for name in flag.names}
    from_seeds = _seed_flags(all_seeds, known)
    flags.extend(from_seeds)
    positionals = from_spec.positionals or from_help.positionals

    stdin_samples = [case.stdin for case in all_seeds if case.stdin]
    file_samples = [content for case in all_seeds for _, content in case.files if content]
    stdin_format, stdin_delimiter = from_spec.stdin_format, from_spec.stdin_delimiter
    has_stdin_section = spec is not None and "stdin" in _read_spec(spec)
    if not has_stdin_section and stdin_samples:
        stdin_format, stdin_delimiter = infer_content_format(stdin_samples)
    if file_samples:  # give help-derived file arguments the format the seed files have
        file_format, file_delimiter = infer_content_format(file_samples)

        def retype(value: ValueSpec | None, source: str) -> ValueSpec | None:
            if value is None or source != "help" or value.kind != "file" or value.role != "input":
                return value
            return replace(value, format=file_format, delimiter=file_delimiter)

        flags = [replace(f, value=retype(f.value, f.source)) for f in flags]
        positionals = tuple(
            replace(p, value=retype(p.value, p.source) or p.value) for p in positionals
        )
    if all_seeds:
        note = f"seeds: {len(all_seeds)} case(s)"
        if from_seeds:
            note += f", {len(from_seeds)} flag(s) seen only in seeds"
        if not has_stdin_section and stdin_samples:
            note += f", stdin format {stdin_format} inferred"
        notes.append(note)
    words = list(dict.fromkeys((*from_spec.words, *_harvest_words(all_seeds))))
    return Grammar(
        flags=tuple(flags),
        positionals=tuple(positionals),
        stdin_format=stdin_format,
        stdin_delimiter=stdin_delimiter,
        words=tuple(words),
        lines=from_spec.lines,
        env=from_spec.env,
        seeds=tuple(all_seeds),
        notes=tuple(notes),
    )

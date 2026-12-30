"""Behavior fingerprints: a coarse, readable summary of what the reference did on an input.

Two inputs with the same fingerprint belong to the same behavior class.  The fingerprint is
deliberately coarse (bucketed counts, character classes, a normalized error message) so that
the number of classes stays bounded and a class means "the program took this kind of path",
not "the program printed exactly this".  All features are insensitive to line order and to
the concrete values of numbers, so measured nondeterminism does not move an input between
classes.
"""

from __future__ import annotations

import re

from behaves_like.model import Case, Observation, text_of

_TOKEN = re.compile(r"\w+|[^\w\s]")
_QUOTED = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"")


def _bucket(n: int) -> str:
    for limit, name in ((0, "0"), (1, "1"), (2, "2"), (5, "few"), (20, "some"), (200, "many")):
        if n <= limit:
            return name
    return "huge"


def _input_tokens(case: Case) -> set[str]:
    tokens: set[str] = set()
    sources = list(case.args) + [name for name, _ in case.files] + [text_of(case.stdin[:4096])]
    for source in sources:
        tokens.update(t for t in _TOKEN.findall(source) if len(t) >= 2)
    return tokens


def stderr_class(case: Case, stderr: bytes) -> str:
    """Normalized first line of stderr: input-derived words, quoted text and digits removed."""
    text = text_of(stderr)
    if not text.strip():
        return "-"
    lines = [line for line in text.split("\n") if line.strip()]
    first = _QUOTED.sub("Q", lines[0])
    known = _input_tokens(case)
    out: list[str] = []
    for token in _TOKEN.findall(first):
        if token.isdigit():
            token = "0"
        elif token in known:
            token = "@"
        if not (out and out[-1] == token and token in ("@", "0", "Q")):
            out.append(token)
    label = " ".join(out)[:60]
    return label + ("+" if len(lines) > 1 else "")


def _charset(text: str) -> str:
    has_digit = any(c.isdigit() for c in text)
    has_alpha = any(c.isalpha() for c in text)
    label = "m" if has_digit and has_alpha else "d" if has_digit else "a" if has_alpha else "p"
    if any(ord(c) > 0x7F for c in text):
        label += "8"
    if any(ord(c) < 0x20 and c not in "\n\t\r" for c in text):
        label += "x"
    return label


def _head(line: str) -> str:
    if not line:
        return "e"
    c = line[0]
    if c.isdigit():
        return "d"
    if c.isalpha():
        return "a"
    if c in "{[":
        return "j"
    if c in "'\"":
        return "q"
    if c.isspace():
        return "s"
    return "n" if c == "-" else "p"


def _input_records(case: Case) -> int:
    data = case.stdin if case.stdin else b"".join(content for _, content in case.files)
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def output_shape(case: Case, stdout: bytes) -> str:
    """Shape features of stdout: size bucket, relation to input size, layout, character classes."""
    if not stdout:
        return "empty"
    text = text_of(stdout)
    lines = text.split("\n")
    final_newline = lines[-1] == ""
    if final_newline:
        lines.pop()
    n_in = _input_records(case)
    rel = "-" if n_in == 0 else "<" if len(lines) < n_in else "=" if len(lines) == n_in else ">"
    widths = {len(line.split()) for line in lines if line.strip()}
    smallest = min(lines) if lines else ""
    fields = min(len(smallest.split()), 4)
    return "".join(
        [
            f"n={_bucket(len(lines))}{rel}",
            "" if final_newline else "!",
            f",w={fields}{'u' if len(widths) <= 1 else 'v'}",
            f",c={_charset(text)}",
            f",h={_head(smallest)}",
        ]
    )


def files_class(case: Case, obs: Observation) -> str:
    if not obs.files:
        return "-"
    inputs = {name for name, _ in case.files}
    labels = []
    for change in obs.files[:3]:
        if change.path in inputs:
            name = "in"
        elif change.path in case.args or any(a.endswith("=" + change.path) for a in case.args):
            name = "@"
        else:
            name = re.sub(r"\d+", "0", change.path)[:24]
        empty = (
            change.state is not None and change.state.kind == "file" and not change.state.content
        )
        labels.append(f"{change.change[0]}:{name}{'(empty)' if empty else ''}")
    if len(obs.files) > 3:
        labels.append(f"+{len(obs.files) - 3}")
    return ",".join(labels)


def fingerprint(case: Case, obs: Observation) -> str:
    """The behavior class of ``obs``: exit status, stderr class, stdout shape, files touched."""
    return " | ".join(
        [
            obs.status,
            "err: " + stderr_class(case, obs.stderr),
            "out: " + output_shape(case, obs.stdout),
            "files: " + files_class(case, obs),
        ]
    )

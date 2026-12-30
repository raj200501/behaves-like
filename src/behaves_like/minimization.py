"""Delta debugging: shrink a failing input to a one-minimal reproducer.

The input is a structure, so it is shrunk component by component with the classic ddmin
loop: the argument list (one unit per argument), the set of input files (one unit per
file), then stdin and each file's content (one unit per line, and, once the content is
short, one unit per character), then the characters of each short argument.  The passes
repeat until a whole round changes nothing.  At that fixpoint the reproducer is one-minimal:
removing any single remaining unit makes the failure disappear.  Units are arguments, files,
lines of content longer than ``char_limit`` characters, and characters of everything
shorter.  An argument may lose all of its characters: the empty string is an argument too,
and "any second argument" is a smaller statement than "the second argument ``0``".  Because
an option and its value only make sense together, the argument pass also tries to remove
every two adjacent arguments at once, which the aligned chunks of ddmin can miss.

Two inputs that fail for the same reason should end as the same reproducer, so that they
can be recognized as one finding.  Removal alone does not achieve that: one input keeps a
file called ``in2.txt`` holding ``3``, the other ``in1.txt`` holding ``m``.  At the fixpoint
the reproducer is therefore *normalized*, each step again only if the failure stays: an
input file that an argument names is renamed to ``a``, ``b``, ... (keeping its extension if
the failure needs it), and every letter and digit of stdin, of the file contents and of the
operands becomes ``a`` (a digit that cannot becomes ``0``); in short content, punctuation
and other characters that the failure does not need become ``a`` as well.  Normalization
never adds a unit, and another round of removal passes follows it, so the result is
one-minimal in its final form.  Arguments that start with ``-`` are left as they are: they
are option names, and another letter there is another option.

The failure predicate is supplied by the caller; for divergences it is "the candidate still
diverges from the reference with the same signature", so shrinking cannot drift from one
defect to another.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

from behaves_like.model import Case, bytes_of, text_of

T = TypeVar("T")
_LINE = re.compile(rb"[^\n]*\n|[^\n]+")
_NAMES = "abcdefghijklmnopqrstuvwxyz"  # names given to input files, in order of first mention
NORMALIZE_LIMIT = 32  # contents up to this many characters are normalized character by character


def ddmin(items: Sequence[T], test: Callable[[list[T]], bool]) -> list[T]:
    """Smallest sublist found for which ``test`` holds; one-minimal when ``test`` is stable.

    ``test(list(items))`` is assumed true.  Only complements are tried (removing one chunk at
    a time), refining chunks until each is a single element; when no single element can be
    removed the result is one-minimal.
    """
    current = list(items)
    chunks = 2
    while len(current) >= 2:
        size = math.ceil(len(current) / chunks)
        starts = range(0, len(current), size)
        for start in starts:
            complement = current[:start] + current[start + size :]
            if test(complement):
                current = complement
                chunks = max(chunks - 1, 2)
                break
        else:
            if size == 1:
                break
            chunks = min(len(current), chunks * 2)
    if len(current) == 1 and test([]):
        return []
    return current


@dataclass(frozen=True)
class MinimizeResult:
    case: Case
    original_size: int
    size: int
    tests: int  # predicate evaluations that ran the programs
    one_minimal: bool  # False when the test budget ran out before the fixpoint


def _with_args(case: Case, args: Sequence[str]) -> Case:
    return Case(tuple(args), case.stdin, case.files)


def _with_files(case: Case, files: Sequence[tuple[str, bytes]]) -> Case:
    return Case(case.args, case.stdin, tuple(files))


def _with_stdin(case: Case, data: bytes) -> Case:
    return Case(case.args, data, case.files)


def _with_file(case: Case, name: str, data: bytes) -> Case:
    others = tuple(item for item in case.files if item[0] != name)
    return Case(case.args, case.stdin, (*others, (name, data)))


def _with_stdin_text(case: Case, text: str) -> Case:
    return _with_stdin(case, bytes_of(text))


def _with_file_text(case: Case, name: str, text: str) -> Case:
    return _with_file(case, name, bytes_of(text))


def _with_arg(case: Case, index: int, value: str) -> Case:
    args = list(case.args)
    args[index] = value
    return Case(tuple(args), case.stdin, case.files)


def _renamed(case: Case, old: str, new: str) -> Case:
    """``case`` with the input file ``old`` called ``new``, in the files and the arguments."""
    args = [
        new if arg == old else arg[: -len(old)] + new if arg.endswith("=" + old) else arg
        for arg in case.args
    ]
    files = [(new if name == old else name, content) for name, content in case.files]
    return Case(tuple(args), case.stdin, tuple(files))


def _mentioned(case: Case) -> list[str]:
    """The input files that an argument names, in the order the arguments mention them."""
    names = {name for name, _ in case.files}
    found: list[str] = []
    for arg in case.args:
        name = arg if arg in names else arg.partition("=")[2]
        if name in names and name not in found:
            found.append(name)
    return found


class _Shrinker:
    """One minimization run: a cached, budgeted predicate and the shrinking passes."""

    def __init__(
        self, case: Case, still_fails: Callable[[Case], bool], max_tests: int, char_limit: int
    ) -> None:
        self._still_fails = still_fails
        self._cache: dict[str, bool] = {case.key(): True}
        self._max_tests = max_tests
        self._char_limit = char_limit
        self.spent = 0
        self.exhausted = False

    def check(self, candidate: Case) -> bool:
        key = candidate.key()
        if key in self._cache:
            return self._cache[key]
        if self.spent >= self._max_tests:
            self.exhausted = True
            return False
        self.spent += 1
        self._cache[key] = self._still_fails(candidate)
        return self._cache[key]

    def _content(self, data: bytes, rebuild: Callable[[bytes], Case]) -> bytes:
        """Shrink stdin or file content: by line, then by character once it is short."""
        lines: list[bytes] = _LINE.findall(data)
        data = b"".join(ddmin(lines, lambda part: self.check(rebuild(b"".join(part)))))
        if 0 < len(data) <= self._char_limit:
            chars = ddmin(
                list(text_of(data)), lambda part: self.check(rebuild(bytes_of("".join(part))))
            )
            data = bytes_of("".join(chars))
        return data

    def _argument(self, case: Case, index: int) -> Case:
        """Shrink the characters of one argument, down to the empty string if that still fails."""
        rebuild = functools.partial(_with_arg, case, index)
        kept = ddmin(list(case.args[index]), lambda part: self.check(rebuild("".join(part))))
        return rebuild("".join(kept))

    def _pairs(self, case: Case) -> Case:
        """Remove adjacent argument pairs (an option and its value) where that still fails."""
        index = 0
        while index + 1 < len(case.args):
            trial = _with_args(case, [*case.args[:index], *case.args[index + 2 :]])
            if self.check(trial):
                case, index = trial, max(index - 1, 0)
            else:
                index += 1
        return case

    def one_round(self, case: Case) -> Case:
        case = _with_args(
            case, ddmin(list(case.args), lambda part: self.check(_with_args(case, part)))
        )
        case = self._pairs(case)
        case = _with_files(
            case, ddmin(list(case.files), lambda part: self.check(_with_files(case, part)))
        )
        case = _with_stdin(case, self._content(case.stdin, functools.partial(_with_stdin, case)))
        for name in [name for name, _ in case.files]:
            content = dict(case.files)[name]
            case = _with_file(
                case, name, self._content(content, functools.partial(_with_file, case, name))
            )
        for index in range(len(case.args)):
            if 0 < len(case.args[index]) <= 64:
                case = self._argument(case, index)
        return case

    def _plain(self, text: str, rebuild: Callable[[str], Case]) -> str:
        """``text`` with its characters replaced by "a" where the failure allows it.

        First all letters and digits at once, which keeps the punctuation that gives content
        its structure.  Then, for short text, every remaining character that is not white
        space on its own: a digit becomes "a" or else "0", anything else becomes "a".
        """
        plain = "".join("a" if char.isalnum() else char for char in text)
        if plain != text and self.check(rebuild(plain)):
            text = plain
        if len(text) > NORMALIZE_LIMIT:
            return text
        chars = list(text)
        for index, char in enumerate(text):
            if char == "a" or char.isspace():
                continue
            for simple in ("a", "0") if char.isdigit() else ("a",):
                trial = [*chars[:index], simple, *chars[index + 1 :]]
                if char == simple or self.check(rebuild("".join(trial))):
                    chars = trial
                    break
        return "".join(chars)

    def normalize(self, case: Case) -> Case:
        """Give the reproducer fixed file names and characters where the failure allows it."""
        for position, name in enumerate(_mentioned(case)[: len(_NAMES)]):
            if "/" in name:
                continue
            letter = _NAMES[position]
            suffix = name[name.rfind(".") :] if "." in name[1:] else ""
            for new in dict.fromkeys([letter, letter + suffix]):
                taken = new in case.args or any(new == other for other, _ in case.files)
                if new == name or len(new) > len(name) or taken:
                    continue
                trial = _renamed(case, name, new)
                if self.check(trial):
                    case = trial
                    break
        stdin = self._plain(text_of(case.stdin), functools.partial(_with_stdin_text, case))
        case = _with_stdin_text(case, stdin)
        for name in [name for name, _ in case.files]:
            rebuild = functools.partial(_with_file_text, case, name)
            case = rebuild(self._plain(text_of(dict(case.files)[name]), rebuild))
        files = {name for name, _ in case.files}
        for index, arg in enumerate(case.args):
            if arg.startswith("-") or arg in files:
                continue
            case = _with_arg(
                case, index, self._plain(arg, functools.partial(_with_arg, case, index))
            )
        return case


def minimize_case(
    case: Case,
    still_fails: Callable[[Case], bool],
    *,
    max_tests: int = 400,
    char_limit: int = 256,
) -> MinimizeResult:
    """Shrink ``case`` while ``still_fails`` holds.  ``still_fails(case)`` is assumed true."""
    shrinker = _Shrinker(case, still_fails, max_tests, char_limit)
    current = case
    verified: Case | None = None  # the last form that a whole round of passes left unchanged
    while not shrinker.exhausted:
        before = current.key()
        current = shrinker.one_round(current)
        if shrinker.exhausted:
            break
        if current.key() != before:
            continue
        verified = current
        current = shrinker.normalize(current)
        if current.key() == before:
            break
    final = current if verified is None else verified
    return MinimizeResult(
        case=final,
        original_size=case.size(),
        size=final.size(),
        tests=shrinker.spent,
        one_minimal=verified is not None,
    )

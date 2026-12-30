#!/usr/bin/env python3
"""calc: evaluate arithmetic expressions (equivalent implementation e1-postfix-fractions).

Written independently of reference.py against the same interface.  A line is checked and
converted to postfix form in one pass with an operator stack (no recursion), the postfix
program is run on a value stack, and values are fractions.Fraction objects.
"""

import sys
from fractions import Fraction

HELP = (
    "Usage: calc [OPTION]... [FILE]...\n"
    "Evaluate arithmetic expressions, one per line of the FILEs or of standard input.\n"
    "\n"
    "  -e, --expr=EXPR       evaluate EXPR instead of reading input (may be repeated)\n"
    "  -p, --precision=N     digits after the point for values that are not whole, 0 to 12\n"
    "                        (default: 6)\n"
    "      --trace           report every parsed line on standard error\n"
    "  -h, --help            show this help and exit\n"
)
LIMIT_BITS = 1400
LIMIT_DIGITS = 400
LIMIT_TOKENS = 200
NAME_START = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
NAME_REST = NAME_START | frozenset("0123456789")
# binding strength of the binary operators; the prefix minus sits between "*" and "^"
STRENGTH = {"+": 1, "-": 1, "*": 2, "/": 2, "%": 2, "neg": 3, "^": 4}


class Trouble(Exception):
    """A line that cannot be evaluated; the text is what the user is told."""


class BadUsage(Exception):
    pass


def split_tokens(line):
    found = []
    at = 0
    end = len(line)
    while at < end:
        char = line[at]
        if char == " " or char == "\t":
            at += 1
            continue
        start = at
        if "0" <= char <= "9":
            while at < end and "0" <= line[at] <= "9":
                at += 1
            if at + 1 < end and line[at] == "." and "0" <= line[at + 1] <= "9":
                at += 1
                while at < end and "0" <= line[at] <= "9":
                    at += 1
            found.append(("num", line[start:at]))
        elif char in NAME_START:
            while at < end and line[at] in NAME_REST:
                at += 1
            found.append(("id", line[start:at]))
        elif char in "+-*/%^(),=":
            at += 1
            found.append((char, char))
        else:
            raise Trouble("syntax error")
    return found


def to_postfix(tokens):
    """Postfix program of an infix token list; raises Trouble for anything malformed.

    Items: ("num", text), ("var", name), ("neg",), ("op", symbol), ("call", name, count).
    """
    program = []
    stack = []  # operators, "(" for grouping and ["call", name, count] for open calls
    want_operand = True
    index = 0
    total = len(tokens)
    while index < total:
        kind, text = tokens[index]
        index += 1
        if want_operand:
            if kind == "num":
                program.append(("num", text))
                want_operand = False
            elif kind == "id":
                if index < total and tokens[index][0] == "(":
                    index += 1
                    if index < total and tokens[index][0] == ")":
                        index += 1
                        program.append(("call", text, 0))
                        want_operand = False
                    else:
                        stack.append(["call", text, 1])
                else:
                    program.append(("var", text))
                    want_operand = False
            elif kind == "(":
                stack.append("(")
            elif kind == "-":
                stack.append("neg")
            elif kind != "+":
                raise Trouble("syntax error")
            continue
        if kind in ("+", "-", "*", "/", "%", "^"):
            while stack and isinstance(stack[-1], str) and stack[-1] != "(":
                above = stack[-1]
                if STRENGTH[above] > STRENGTH[kind] or (
                    STRENGTH[above] == STRENGTH[kind] and kind != "^"
                ):
                    program.append(("neg",) if above == "neg" else ("op", above))
                    stack.pop()
                else:
                    break
            stack.append(kind)
            want_operand = True
        elif kind == ")" or kind == ",":
            while stack and isinstance(stack[-1], str) and stack[-1] != "(":
                above = stack.pop()
                program.append(("neg",) if above == "neg" else ("op", above))
            if not stack:
                raise Trouble("syntax error")
            if kind == ",":
                if stack[-1] == "(":
                    raise Trouble("syntax error")
                stack[-1][2] += 1
                want_operand = True
            else:
                opened = stack.pop()
                if opened != "(":
                    program.append(("call", opened[1], opened[2]))
        else:
            raise Trouble("syntax error")
    if want_operand:
        raise Trouble("syntax error")
    while stack:
        above = stack.pop()
        if not isinstance(above, str) or above == "(":
            raise Trouble("syntax error")
        program.append(("neg",) if above == "neg" else ("op", above))
    return program


def bounded(value):
    if abs(value.numerator).bit_length() > LIMIT_BITS:
        raise Trouble("result too large")
    if value.denominator.bit_length() > LIMIT_BITS:
        raise Trouble("result too large")
    return value


def apply_operator(symbol, left, right):
    if symbol == "+":
        return bounded(left + right)
    if symbol == "-":
        return bounded(left - right)
    if symbol == "*":
        return bounded(left * right)
    if symbol == "^":
        if right.denominator != 1 or not -999 <= right.numerator <= 999:
            raise Trouble("invalid exponent")
        if right.numerator < 0 and left == 0:
            raise Trouble("division by zero")
        return bounded(left ** int(right.numerator))
    if right == 0:
        raise Trouble("division by zero")
    ratio = bounded(left / right)
    if symbol == "/":
        return ratio
    multiple = bounded(right * (ratio.numerator // ratio.denominator))
    return bounded(left - multiple)


def apply_function(name, arguments):
    if name == "abs":
        if len(arguments) != 1:
            raise Trouble("wrong number of arguments for abs")
        return abs(arguments[0])
    if name == "floor":
        if len(arguments) != 1:
            raise Trouble("wrong number of arguments for floor")
        return Fraction(arguments[0].numerator // arguments[0].denominator)
    if name == "min" or name == "max":
        if not arguments:
            raise Trouble("wrong number of arguments for " + name)
        return min(arguments) if name == "min" else max(arguments)
    raise Trouble("unknown function: " + name)


def execute(program, variables):
    values = []
    for item in program:
        tag = item[0]
        if tag == "num":
            digits = item[1].replace(".", "")
            if len(digits) > LIMIT_DIGITS:
                raise Trouble("result too large")
            point = item[1].find(".")
            places = 0 if point < 0 else len(item[1]) - point - 1
            values.append(bounded(Fraction(int(digits), 10**places)))
        elif tag == "var":
            if item[1] not in variables:
                raise Trouble("undefined variable: " + item[1])
            values.append(variables[item[1]])
        elif tag == "neg":
            values.append(-values.pop())
        elif tag == "op":
            right = values.pop()
            left = values.pop()
            values.append(apply_operator(item[1], left, right))
        else:
            count = item[2]
            arguments = values[len(values) - count :] if count else []
            del values[len(values) - count :]
            values.append(apply_function(item[1], arguments))
    return values[0]


def as_text(value, places):
    if value.denominator == 1:
        return str(value.numerator)
    unit = 10**places
    count, rest = divmod(abs(value.numerator) * unit, value.denominator)
    if 2 * rest >= value.denominator:
        count += 1
    if count == 0:
        return "0"
    head, tail = divmod(count, unit)
    text = str(head)
    if places and tail:
        text += "." + ("0" * places + str(tail))[-places:].rstrip("0")
    return ("-" if value < 0 else "") + text


def say(text):
    sys.stderr.buffer.write(("calc: " + text + "\n").encode("utf-8", "surrogateescape"))


def settings(argv):
    places = "6"
    trace = False
    expressions = []
    names = []
    queue = list(argv)
    while queue:
        word = queue.pop(0)
        if word == "--":
            names += queue
            break
        if word == "-h" or word == "--help":
            sys.stdout.write(HELP)
            raise SystemExit(0)
        if word == "--trace":
            trace = True
        elif word in ("-e", "--expr", "-p", "--precision"):
            if not queue:
                raise BadUsage("option " + word + " requires a value")
            if word in ("-e", "--expr"):
                expressions.append(queue.pop(0))
            else:
                places = queue.pop(0)
        elif word.startswith("--expr="):
            expressions.append(word[7:])
        elif word.startswith("--precision="):
            places = word[12:]
        elif word.startswith("-") and len(word) > 1:
            raise BadUsage("unknown option: " + word)
        else:
            names.append(word)
    if places not in [str(n) for n in range(13)] + ["0" + str(n) for n in range(10)]:
        raise BadUsage("invalid precision: " + places)
    if expressions and names:
        raise BadUsage("-e cannot be combined with FILE")
    return int(places), trace, expressions, names


def handle(line, label, places, trace, variables, printed):
    """Process one line; True when it gave no trouble."""
    try:
        tokens = split_tokens(line)
        if len(tokens) > LIMIT_TOKENS:
            raise Trouble("syntax error")
        assigned = None
        if len(tokens) > 1 and tokens[0][0] == "id" and tokens[1][0] == "=":
            assigned = tokens[0][1]
            tokens = tokens[2:]
        program = to_postfix(tokens)
    except Trouble as trouble:
        say(label + ": " + str(trouble))
        return False
    outcome = None
    try:
        result = execute(program, variables)
    except Trouble as trouble:
        say(label + ": " + str(trouble))
    else:
        outcome = as_text(result, places)
        if assigned is None:
            printed.append(outcome)
        else:
            variables[assigned] = result
    if trace:
        say("trace: %s: node %s -> %s" % (label, hex(id(program)), outcome or "error"))
    return outcome is not None


def run(argv):
    places, trace, expressions, names = settings(argv)
    variables = {}
    printed = []
    clean = True
    if expressions:
        for position, expression in enumerate(expressions):
            label = "-e:" + str(position + 1)
            clean = handle(expression, label, places, trace, variables, printed) and clean
    else:
        contents = []  # every FILE is read before the first line is evaluated
        for name in names or ["-"]:
            if name == "-":
                contents.append((name, sys.stdin.buffer.read()))
                continue
            try:
                with open(name, "rb") as stream:
                    contents.append((name, stream.read()))
            except OSError:
                say(name + ": cannot read")
                clean = False
        for name, raw in contents:
            row = 0
            for line in raw.decode("utf-8", "surrogateescape").split("\n"):
                row += 1
                body = line.lstrip(" \t")
                if body.rstrip(" \t") == "" or body[0] == "#":
                    continue
                label = name + ":" + str(row)
                clean = handle(line, label, places, trace, variables, printed) and clean
    sys.stdout.write("".join(text + "\n" for text in printed))
    return 0 if clean else 1


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except BadUsage as problem:
        say(str(problem))
        sys.exit(2)

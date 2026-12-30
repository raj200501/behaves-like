#!/usr/bin/env python3
"""calc: evaluate arithmetic expressions (variant v2-power-groups-left).

Usage: calc [-p N] [-e EXPR]... [--trace] [FILE]...

Each line of the input (the FILEs in order, or standard input without FILE or for "-") is
an expression or an assignment NAME = EXPRESSION; lines that are blank or start with "#" are
skipped.  All FILEs are read before the first line is evaluated, and one that cannot be
read is reported then and left out.  With -e the EXPRs are evaluated in order instead, one
line each (none is skipped), and FILE must not be given.  The value of an expression is
printed on its own line; an assignment prints nothing.  Variables keep their values from
line to line.

Expressions: numbers written as digits with an optional "." and more digits; names made
of letters, digits and "_"; parentheses; the operators, loosest first: + and -, then * / %,
then unary - and +, then ^ (power, grouping to the right, so -2 ^ 2 is -4 and 2 ^ 3 ^ 2 is
512); and the functions abs(x), floor(x), min(x, ...) and max(x, ...).  Spaces and tabs
may separate tokens, and a line may hold at most 200 tokens.

Arithmetic is exact on fractions.  a % b is a - b * floor(a / b).  An exponent must be a
whole number between -999 and 999.  A value whose numerator or denominator needs more than
1400 bits, or a number written with more than 400 digits, is too large.

A whole number is printed in full.  Any other value is rounded to N digits after the point
(-p, 0 to 12, default 6; halves round away from zero) and printed without trailing zeros;
a value that rounds to zero is printed as 0.

A line that cannot be evaluated is reported on standard error as "calc: NAME:LINE: PROBLEM"
and gives no output; NAME is the file name, "-" for standard input or "-e", and for -e LINE
counts the expressions.  Problems: syntax error, undefined variable: X, unknown function:
X, wrong number of arguments for X, division by zero, invalid exponent, result too large.
Syntax is checked before anything is evaluated; evaluation goes from left to right, and a
function is looked up after its arguments were evaluated.

With --trace every line that parsed is also reported on standard error, after its problem
if it has one: "calc: trace: NAME:LINE: node ADDRESS -> VALUE", where ADDRESS identifies
the parsed expression in memory and VALUE is the printed value, or "error".

Exit status: 0; 1 when a line was reported or a FILE could not be read; 2 after a usage
error.

Planted divergence: The ^ operator groups to the left, so 2 ^ 3 ^ 2 is 64 instead of 512;
visible only when a power is raised to a further power.
"""

import math
import sys

USAGE = """\
Usage: calc [OPTION]... [FILE]...
Evaluate arithmetic expressions, one per line of the FILEs or of standard input.

  -e, --expr=EXPR       evaluate EXPR instead of reading input (may be repeated)
  -p, --precision=N     digits after the point for values that are not whole, 0 to 12
                        (default: 6)
      --trace           report every parsed line on standard error
  -h, --help            show this help and exit
"""
DIGITS = "0123456789"
LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
MAX_BITS = 1400
MAX_DIGITS = 400
MAX_TOKENS = 200


class Problem(Exception):
    pass


def usage_error(message):
    sys.stderr.write(f"calc: {message}\n")
    sys.exit(2)


def parse_args(argv):
    options = {"precision": "6", "trace": False}
    expressions = []
    files = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        name, equals, value = arg.partition("=")
        if arg == "--":
            files.extend(argv[index:])
            break
        if arg in ("-h", "--help"):
            sys.stdout.write(USAGE)
            sys.exit(0)
        if arg == "--trace":
            options["trace"] = True
        elif arg in ("-e", "--expr", "-p", "--precision"):
            if index >= len(argv):
                usage_error(f"option {arg} requires a value")
            if arg in ("-e", "--expr"):
                expressions.append(argv[index])
            else:
                options["precision"] = argv[index]
            index += 1
        elif equals and name == "--expr":
            expressions.append(value)
        elif equals and name == "--precision":
            options["precision"] = value
        elif arg.startswith("-") and arg != "-":
            usage_error(f"unknown option: {arg}")
        else:
            files.append(arg)
    precision = options["precision"]
    if not 1 <= len(precision) <= 2 or any(char not in DIGITS for char in precision):
        usage_error(f"invalid precision: {precision}")
    if int(precision) > 12:
        usage_error(f"invalid precision: {precision}")
    options["precision"] = int(precision)
    if expressions and files:
        usage_error("-e cannot be combined with FILE")
    return options, expressions, files


# Values are pairs (numerator, denominator) in lowest terms with a positive denominator.


def make(numerator, denominator):
    if denominator < 0:
        numerator, denominator = -numerator, -denominator
    divisor = math.gcd(numerator, denominator)
    if divisor > 1:
        numerator, denominator = numerator // divisor, denominator // divisor
    if abs(numerator).bit_length() > MAX_BITS or denominator.bit_length() > MAX_BITS:
        raise Problem("result too large")
    return (numerator, denominator)


def floor_of(value):
    return value[0] // value[1]


def tokenize(text):
    """Tokens as (kind, text) pairs; kind is "number", "name" or the operator itself."""
    tokens = []
    position = 0
    while position < len(text):
        char = text[position]
        if char in " \t":
            position += 1
        elif char in DIGITS:
            end = position
            while end < len(text) and text[end] in DIGITS:
                end += 1
            if end + 1 < len(text) and text[end] == "." and text[end + 1] in DIGITS:
                end += 1
                while end < len(text) and text[end] in DIGITS:
                    end += 1
            tokens.append(("number", text[position:end]))
            position = end
        elif char in LETTERS:
            end = position
            while end < len(text) and (text[end] in LETTERS or text[end] in DIGITS):
                end += 1
            tokens.append(("name", text[position:end]))
            position = end
        elif char in "+-*/%^(),=":
            tokens.append((char, char))
            position += 1
        else:
            raise Problem("syntax error")
    return tokens


class Parser:
    """Recursive descent over the token list; builds nested tuples."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.position = 0

    def peek(self):
        return self.tokens[self.position][0] if self.position < len(self.tokens) else None

    def take(self):
        token = self.tokens[self.position]
        self.position += 1
        return token

    def expect(self, kind):
        if self.peek() != kind:
            raise Problem("syntax error")
        return self.take()

    def expression(self):
        node = self.term()
        while self.peek() in ("+", "-"):
            operator = self.take()[0]
            node = (operator, node, self.term())
        return node

    def term(self):
        node = self.unary()
        while self.peek() in ("*", "/", "%"):
            operator = self.take()[0]
            node = (operator, node, self.unary())
        return node

    def unary(self):
        if self.peek() == "-":
            self.take()
            return ("negate", self.unary())
        if self.peek() == "+":
            self.take()
            return self.unary()
        return self.power()

    def power(self):
        node = self.atom()
        while self.peek() == "^":
            self.take()
            negative = False
            while self.peek() in ("-", "+"):
                negative ^= self.take()[0] == "-"
            operand = self.atom()
            node = ("^", node, ("negate", operand) if negative else operand)
        return node

    def atom(self):
        kind = self.peek()
        if kind == "number":
            return ("number", self.take()[1])
        if kind == "name":
            name = self.take()[1]
            if self.peek() != "(":
                return ("variable", name)
            self.take()
            arguments = []
            if self.peek() != ")":
                arguments.append(self.expression())
                while self.peek() == ",":
                    self.take()
                    arguments.append(self.expression())
            self.expect(")")
            return ("call", name, arguments)
        if kind == "(":
            self.take()
            node = self.expression()
            self.expect(")")
            return node
        raise Problem("syntax error")


def parse_line(text):
    """(target name or None, expression tree) of one line."""
    tokens = tokenize(text)
    if len(tokens) > MAX_TOKENS:
        raise Problem("syntax error")
    target = None
    if len(tokens) >= 2 and tokens[0][0] == "name" and tokens[1][0] == "=":
        target = tokens[0][1]
        tokens = tokens[2:]
    parser = Parser(tokens)
    tree = parser.expression()
    if parser.peek() is not None:
        raise Problem("syntax error")
    return target, tree


def literal(text):
    whole, _, fraction = text.partition(".")
    if len(whole) + len(fraction) > MAX_DIGITS:
        raise Problem("result too large")
    return make(int(whole + fraction), 10 ** len(fraction))


def power(base, exponent):
    if exponent[1] != 1 or abs(exponent[0]) > 999:
        raise Problem("invalid exponent")
    count = exponent[0]
    if count < 0:
        if base[0] == 0:
            raise Problem("division by zero")
        base, count = (base[1], base[0]), -count
    return make(base[0] ** count, base[1] ** count)


def call(name, values):
    if name not in ("abs", "floor", "min", "max"):
        raise Problem(f"unknown function: {name}")
    if not values or (name in ("abs", "floor") and len(values) != 1):
        raise Problem(f"wrong number of arguments for {name}")
    if name == "abs":
        return (abs(values[0][0]), values[0][1])
    if name == "floor":
        return (floor_of(values[0]), 1)
    best = values[0]
    for value in values[1:]:
        smaller = value[0] * best[1] < best[0] * value[1]
        if smaller == (name == "min") and value != best:
            best = value
    return best


def evaluate(node, variables):
    kind = node[0]
    if kind == "number":
        return literal(node[1])
    if kind == "variable":
        if node[1] not in variables:
            raise Problem(f"undefined variable: {node[1]}")
        return variables[node[1]]
    if kind == "negate":
        value = evaluate(node[1], variables)
        return (-value[0], value[1])
    if kind == "call":
        return call(node[1], [evaluate(argument, variables) for argument in node[2]])
    left = evaluate(node[1], variables)
    right = evaluate(node[2], variables)
    if kind == "+":
        return make(left[0] * right[1] + right[0] * left[1], left[1] * right[1])
    if kind == "-":
        return make(left[0] * right[1] - right[0] * left[1], left[1] * right[1])
    if kind == "*":
        return make(left[0] * right[0], left[1] * right[1])
    if kind == "^":
        return power(left, right)
    if right[0] == 0:
        raise Problem("division by zero")
    quotient = make(left[0] * right[1], left[1] * right[0])
    if kind == "/":
        return quotient
    product = make(right[0] * floor_of(quotient), right[1])
    return make(left[0] * product[1] - product[0] * left[1], left[1] * product[1])


def show(value, precision):
    numerator, denominator = value
    if denominator == 1:
        return str(numerator)
    scale = 10**precision
    scaled = (2 * abs(numerator) * scale + denominator) // (2 * denominator)
    if scaled == 0:
        return "0"
    whole, fraction = divmod(scaled, scale)
    digits = str(fraction).rjust(precision, "0").rstrip("0") if precision else ""
    text = str(whole) + ("." + digits if digits else "")
    return "-" + text if numerator < 0 else text


def complain(message):
    sys.stderr.buffer.write(f"calc: {message}\n".encode("utf-8", errors="surrogateescape"))


def run_line(text, where, options, variables, output):
    """Evaluate one line; returns False when it was reported as a problem."""
    try:
        target, tree = parse_line(text)
    except Problem as problem:
        complain(f"{where}: {problem}")
        return False
    shown = "error"
    try:
        value = evaluate(tree, variables)
    except Problem as problem:
        complain(f"{where}: {problem}")
    else:
        shown = show(value, options["precision"])
        if target is None:
            output.append(shown + "\n")
        else:
            variables[target] = value
    if options["trace"]:
        complain(f"trace: {where}: node {hex(id(tree))} -> {shown}")
    return shown != "error"


def main(argv):
    options, expressions, files = parse_args(argv)
    status = 0
    variables = {}
    output = []
    if expressions:
        sources = [("-e", expressions)]
    else:
        sources = []
        for name in files or ["-"]:
            if name == "-":
                data = sys.stdin.buffer.read()
            else:
                try:
                    with open(name, "rb") as handle:
                        data = handle.read()
                except OSError:
                    complain(f"{name}: cannot read")
                    status = 1
                    continue
            sources.append((name, data.decode("utf-8", errors="surrogateescape").split("\n")))
    for name, lines in sources:
        for number, line in enumerate(lines, start=1):
            stripped = line.strip(" \t")
            if name != "-e" and (stripped == "" or stripped.startswith("#")):
                continue
            if not run_line(line, f"{name}:{number}", options, variables, output):
                status = 1
    sys.stdout.write("".join(output))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

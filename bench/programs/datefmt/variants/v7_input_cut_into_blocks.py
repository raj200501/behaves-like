#!/usr/bin/env python3
"""datefmt: reformat calendar dates, one per line (variant v7-input-cut-into-blocks).

Usage: datefmt [-f FORMAT] [-a N] [--strict] [--header] [FILE]...

Every line of the input (the FILEs in order, or standard input without FILE or for "-") is
a date written YYYY-MM-DD or DD.MM.YYYY, with four-digit years 0001 to 9999 and two-digit
months and days; spaces and tabs around it are ignored and blank lines are skipped.  Each
date is printed on its own line in FORMAT (default %Y-%m-%d), after adding N days with -a.

FORMAT directives: %Y year (four digits), %y year without century, %m month, %d day,
%e day padded with a space, %j day of the year (three digits), %a and %A weekday name,
%b and %B month name, %u weekday number (Monday is 1), %G and %V ISO 8601 week-numbering
year and week, %F for %Y-%m-%d, %% for a percent sign.  Any other directive is a usage
error.  The calendar is the proleptic Gregorian one and names are English.

A line that is not a valid date, or whose date leaves the years 0001 to 9999 after -a, is
reported on standard error as "datefmt: NAME:LINE: invalid date: TEXT" (or ": date out of
range") and skipped; NAME is the file name or "-".  With --strict the run stops at the
first such line.  With --header the output starts with "# generated " and the current UTC
time.

Exit status: 0; 1 when a line was reported or a FILE could not be read; 2 after a usage
error.

Planted divergence: The input is processed in blocks of 4096 bytes, so a line that spans two
blocks is treated as two lines and later line numbers shift. Threshold: only inputs longer
than 4096 bytes.
"""

import datetime
import sys
import time

USAGE = """\
Usage: datefmt [OPTION]... [FILE]...
Reformat the dates found one per line in the FILEs (standard input without FILE or for -).

  -f, --format=FORMAT   output format (default: %Y-%m-%d)
  -a, --add-days=N      add N days before formatting; N may be negative
      --strict          stop at the first line that is not a valid date
      --header          start the output with a "# generated TIME" line
  -h, --help            show this help and exit

FORMAT directives: %Y %y %m %d %e %j %a %A %b %B %u %G %V %F %%
"""
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
DIRECTIVES = "YymdejaAbBuGVF%"
VALUE_OPTIONS = {"-f": "format", "--format": "format", "-a": "add", "--add-days": "add"}
DIGITS = "0123456789"


def usage_error(message):
    sys.stderr.write(f"datefmt: {message}\n")
    sys.exit(2)


def parse_args(argv):
    options = {"format": "%Y-%m-%d", "add": "0", "strict": False, "header": False}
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
        if arg == "--strict":
            options["strict"] = True
        elif arg == "--header":
            options["header"] = True
        elif arg in VALUE_OPTIONS:
            if index >= len(argv):
                usage_error(f"option {arg} requires a value")
            options[VALUE_OPTIONS[arg]] = argv[index]
            index += 1
        elif equals and name.startswith("--") and name in VALUE_OPTIONS:
            options[VALUE_OPTIONS[name]] = value
        elif arg.startswith("-") and arg != "-":
            usage_error(f"unknown option: {arg}")
        else:
            files.append(arg)
    days = options["add"]
    digits = days[1:] if days[:1] in ("-", "+") else days
    if not digits or len(digits) > 7 or any(char not in DIGITS for char in digits):
        usage_error(f"invalid number of days: {days}")
    options["add"] = int(days)
    pattern = options["format"]
    position = 0
    while position < len(pattern):
        if pattern[position] == "%":
            directive = pattern[position + 1 : position + 2]
            if directive == "" or directive not in DIRECTIVES:
                usage_error(f"unknown format directive: %{directive}")
            position += 1
        position += 1
    return options, files


def all_digits(text):
    return text != "" and all(char in DIGITS for char in text)


def parse_date(text):
    """The date written in ``text``, or None."""
    if len(text) != 10:
        return None
    if text[4] == "-" and text[7] == "-":
        year, month, day = text[0:4], text[5:7], text[8:10]
    elif text[2] == "." and text[5] == ".":
        day, month, year = text[0:2], text[3:5], text[6:10]
    else:
        return None
    if not (all_digits(year) and all_digits(month) and all_digits(day)):
        return None
    try:
        return datetime.date(int(year), int(month), int(day))
    except ValueError:
        return None


def render(date, pattern):
    iso_year, iso_week, iso_weekday = date.isocalendar()
    values = {
        "Y": f"{date.year:04d}",
        "y": f"{date.year % 100:02d}",
        "m": f"{date.month:02d}",
        "d": f"{date.day:02d}",
        "e": f"{date.day:2d}",
        "j": f"{date.timetuple().tm_yday:03d}",
        "a": WEEKDAYS[iso_weekday - 1][:3],
        "A": WEEKDAYS[iso_weekday - 1],
        "b": MONTHS[date.month - 1][:3],
        "B": MONTHS[date.month - 1],
        "u": str(iso_weekday),
        "G": f"{iso_year:04d}",
        "V": f"{iso_week:02d}",
        "F": f"{date.year:04d}-{date.month:02d}-{date.day:02d}",
        "%": "%",
    }
    out = []
    position = 0
    while position < len(pattern):
        char = pattern[position]
        if char == "%":
            position += 1
            out.append(values[pattern[position]])
        else:
            out.append(char)
        position += 1
    return "".join(out)


def main(argv):
    options, files = parse_args(argv)
    status = 0
    output = []
    if options["header"]:
        output.append(time.strftime("# generated %Y-%m-%dT%H:%M:%SZ\n", time.gmtime()))
    stopped = False
    for name in files or ["-"]:
        if stopped:
            break
        if name == "-":
            data = sys.stdin.buffer.read()
        else:
            try:
                with open(name, "rb") as handle:
                    data = handle.read()
            except OSError:
                sys.stderr.write(f"datefmt: {name}: cannot read\n")
                status = 1
                continue
        lines = []
        for start in range(0, max(len(data), 1), 4096):
            block = data[start : start + 4096]
            lines.extend(block.decode("utf-8", errors="surrogateescape").split("\n"))
        for number, line in enumerate(lines, start=1):
            text = line.strip(" \t")
            if text == "":
                continue
            date = parse_date(text)
            problem = None
            if date is None:
                problem = f"invalid date: {text}"
            else:
                try:
                    date = date + datetime.timedelta(days=options["add"])
                except OverflowError:
                    problem = "date out of range"
            if problem is not None:
                message = f"datefmt: {name}:{number}: {problem}\n"
                sys.stderr.buffer.write(message.encode("utf-8", errors="surrogateescape"))
                status = 1
                if options["strict"]:
                    stopped = True
                    break
                continue
            output.append(render(date, options["format"]) + "\n")
    sys.stdout.buffer.write("".join(output).encode("utf-8", errors="surrogateescape"))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

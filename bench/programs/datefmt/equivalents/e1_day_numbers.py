#!/usr/bin/env python3
"""datefmt: reformat calendar dates, one per line (equivalent implementation e1-day-numbers).

Written independently of reference.py against the same interface.  It does not use the
datetime module: dates are converted to day numbers and back with era arithmetic, and the
weekday, the day of the year and the ISO week are derived from day numbers.  The format is
compiled once into a list of pieces instead of being scanned for every line.
"""

import sys
import time

HELP = "\n".join(
    [
        "Usage: datefmt [OPTION]... [FILE]...",
        "Reformat the dates found one per line in the FILEs"
        " (standard input without FILE or for -).",
        "",
        "  -f, --format=FORMAT   output format (default: %Y-%m-%d)",
        "  -a, --add-days=N      add N days before formatting; N may be negative",
        "      --strict          stop at the first line that is not a valid date",
        '      --header          start the output with a "# generated TIME" line',
        "  -h, --help            show this help and exit",
        "",
        "FORMAT directives: %Y %y %m %d %e %j %a %A %b %B %u %G %V %F %%",
        "",
    ]
)
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTH_NAMES = (
    "January February March April May June July August September October November December"
).split()
MONTH_LENGTHS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


class Usage(Exception):
    pass


def day_number(year, month, day):
    """Days from 1970-01-01 to the given date (negative before it)."""
    if month <= 2:
        year -= 1
    era = year // 400
    year_of_era = year - era * 400
    shifted_month = month - 3 if month > 2 else month + 9
    day_of_year = (153 * shifted_month + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year
    return era * 146097 + day_of_era - 719468


def calendar_date(number):
    """(year, month, day) of a day number."""
    number += 719468
    era = number // 146097
    day_of_era = number - era * 146097
    year_of_era = (
        day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096
    ) // 365
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    shifted_month = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * shifted_month + 2) // 5 + 1
    month = shifted_month + 3 if shifted_month < 10 else shifted_month - 9
    year = year_of_era + era * 400
    return (year + 1 if month <= 2 else year), month, day


FIRST_DAY = day_number(1, 1, 1)
LAST_DAY = day_number(9999, 12, 31)


def is_leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def number_of(text):
    """Day number of the date written in text, or None when it is not a valid date."""
    if len(text) != 10:
        return None
    if text[4] == "-" == text[7]:
        parts = (text[:4], text[5:7], text[8:])
    elif text[2] == "." == text[5]:
        parts = (text[6:], text[3:5], text[:2])
    else:
        return None
    for part in parts:
        if part.strip("0123456789") != "":
            return None
    year, month, day = (int(part) for part in parts)
    if year < 1 or not 1 <= month <= 12 or day < 1:
        return None
    limit = 29 if month == 2 and is_leap(year) else MONTH_LENGTHS[month - 1]
    if day > limit:
        return None
    return day_number(year, month, day)


def pad(value, width, fill="0"):
    text = str(value)
    return fill * (width - len(text)) + text


def field(code, number):
    year, month, day = calendar_date(number)
    weekday = (number + 3) % 7  # 0 is Monday
    if code == "Y":
        return pad(year, 4)
    if code == "y":
        return pad(year % 100, 2)
    if code == "m":
        return pad(month, 2)
    if code == "d":
        return pad(day, 2)
    if code == "e":
        return pad(day, 2, " ")
    if code == "j":
        return pad(number - day_number(year, 1, 1) + 1, 3)
    if code == "a":
        return DAY_NAMES[weekday][:3]
    if code == "A":
        return DAY_NAMES[weekday]
    if code == "b":
        return MONTH_NAMES[month - 1][:3]
    if code == "B":
        return MONTH_NAMES[month - 1]
    if code == "u":
        return str(weekday + 1)
    if code == "F":
        return pad(year, 4) + "-" + pad(month, 2) + "-" + pad(day, 2)
    thursday = number - weekday + 3
    week_year = calendar_date(thursday)[0]
    if code == "G":
        return pad(week_year, 4)
    return pad((thursday - day_number(week_year, 1, 1)) // 7 + 1, 2)  # %V


def compile_format(pattern):
    """The format as a list of (is_directive, text) pieces."""
    pieces = []
    literal = ""
    cursor = 0
    while cursor < len(pattern):
        if pattern[cursor] != "%":
            literal += pattern[cursor]
            cursor += 1
            continue
        code = pattern[cursor + 1] if cursor + 1 < len(pattern) else ""
        if code == "" or code not in "YymdejaAbBuGVF%":
            raise Usage("unknown format directive: %" + code)
        if code == "%":
            literal += "%"
        else:
            if literal:
                pieces.append((False, literal))
                literal = ""
            pieces.append((True, code))
        cursor += 2
    if literal:
        pieces.append((False, literal))
    return pieces


def read_options(argv):
    pattern = "%Y-%m-%d"
    days = "0"
    strict = header = False
    names = []
    rest = list(argv)
    while rest:
        word = rest.pop(0)
        if word == "--":
            names.extend(rest)
            break
        if word in ("-h", "--help"):
            sys.stdout.write(HELP)
            raise SystemExit(0)
        if word == "--strict":
            strict = True
        elif word == "--header":
            header = True
        elif word in ("-f", "--format", "-a", "--add-days"):
            if not rest:
                raise Usage("option " + word + " requires a value")
            if word in ("-f", "--format"):
                pattern = rest.pop(0)
            else:
                days = rest.pop(0)
        elif word.startswith("--format="):
            pattern = word[len("--format=") :]
        elif word.startswith("--add-days="):
            days = word[len("--add-days=") :]
        elif word != "-" and word.startswith("-"):
            raise Usage("unknown option: " + word)
        else:
            names.append(word)
    magnitude = days[1:] if days.startswith(("+", "-")) else days
    if not 1 <= len(magnitude) <= 7 or magnitude.strip("0123456789") != "":
        raise Usage("invalid number of days: " + days)
    shift = int(magnitude)
    if days.startswith("-"):
        shift = -shift
    return compile_format(pattern), shift, strict, header, names


def current_time_line():
    seconds = int(time.time())
    days, remainder = divmod(seconds, 86400)
    year, month, day = calendar_date(days)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    stamp = "%s-%s-%sT%s:%s:%sZ" % (
        pad(year, 4),
        pad(month, 2),
        pad(day, 2),
        pad(hours, 2),
        pad(minutes, 2),
        pad(secs, 2),
    )
    return "# generated " + stamp + "\n"


def run(argv):
    pieces, shift, strict, header, names = read_options(argv)
    produced = [current_time_line()] if header else []
    failed = False
    for name in names if names else ["-"]:
        if name == "-":
            raw = sys.stdin.buffer.read()
        else:
            try:
                with open(name, "rb") as stream:
                    raw = stream.read()
            except OSError:
                sys.stderr.write("datefmt: " + name + ": cannot read\n")
                failed = True
                continue
        halted = False
        row = 0
        for row_text in raw.decode("utf-8", "surrogateescape").split("\n"):
            row += 1
            trimmed = row_text.strip("\t ")
            if not trimmed:
                continue
            number = number_of(trimmed)
            if number is None:
                complaint = "invalid date: " + trimmed
            else:
                number += shift
                complaint = None if FIRST_DAY <= number <= LAST_DAY else "date out of range"
            if complaint is not None:
                report = "datefmt: %s:%d: %s\n" % (name, row, complaint)
                sys.stderr.buffer.write(report.encode("utf-8", "surrogateescape"))
                failed = True
                if strict:
                    halted = True
                    break
                continue
            produced.append(
                "".join(field(text, number) if directive else text for directive, text in pieces)
                + "\n"
            )
        if halted:
            break
    sys.stdout.buffer.write("".join(produced).encode("utf-8", "surrogateescape"))
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except Usage as problem:
        sys.stderr.write("datefmt: " + str(problem) + "\n")
        sys.exit(2)

"""Validate environment variables without printing their values."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _has_closing_quote(value):
    """Return whether an opened single-line quote is closed, ignoring escapes."""
    quote = value[0]
    escaped = False
    for char in value[1:]:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == quote:
            return True
    return False


def _read_contract(path):
    if path != "-":
        return Path(path).read_text(encoding="utf-8-sig")
    # Read CLI stdin as bytes to match files regardless of locale, encoding
    # overrides or surrogateescape. Text-only streams (e.g. StringIO) still
    # must contain valid Unicode scalar values.
    source = getattr(sys.stdin, "buffer", None)
    if source is not None:
        return source.read().decode("utf-8-sig", errors="strict")
    text = sys.stdin.read()
    text.encode("utf-8", errors="strict")
    return text.removeprefix("\ufeff")


def read_names(path):
    names = []
    seen = set()
    text = _read_contract(path)
    # Only conventional file line endings separate declarations. Unicode
    # separators and other control characters may occur inside ignored values;
    # splitlines() would treat them as records and potentially expose fragments.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for number, line in enumerate(text.split("\n"), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("export ", "export\t")):
            line = line[7:].lstrip()
        declaration, separator, value = line.partition("=")
        name = declaration.strip()
        if not NAME.fullmatch(name):
            raise ValueError(f"{path}:{number}: invalid variable name")
        value = value.lstrip()
        # Reject unsupported multiline values before their continuation can be
        # interpreted as a variable name and printed in a missing-name report.
        if separator and value.startswith(("'", '"')) and not _has_closing_quote(value):
            raise ValueError(f"{path}:{number}: unterminated quoted value")
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def check(names, environ, allow_empty=False):
    return [name for name in names if name not in environ or (not allow_empty and not environ[name])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", help="Contract file, or - to read standard input")
    parser.add_argument("--allow-empty", action="store_true", help="Accept variables with empty values")
    parser.add_argument("--json", action="store_true", help="Output a machine-readable report")
    parser.add_argument("--optional", action="append", default=[], metavar="NAME",
                        help="Allow a listed variable to be absent or empty; repeatable")
    args = parser.parse_args(argv)
    try:
        names = read_names(args.contract)
    except UnicodeError:
        print("envcontract: contract must be valid UTF-8", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"envcontract: {exc}", file=sys.stderr)
        return 2
    for index, name in enumerate(args.optional, 1):
        if not NAME.fullmatch(name):
            print(f"envcontract: invalid optional variable name (option {index})", file=sys.stderr)
            return 2
    invalid_optional = sorted(set(args.optional) - set(names))
    if invalid_optional:
        print("envcontract: optional names not in contract: " + ", ".join(invalid_optional), file=sys.stderr)
        return 2
    optional = set(args.optional)
    required = [name for name in names if name not in optional]
    missing = check(required, os.environ, args.allow_empty)
    if args.json:
        print(json.dumps({"ok": not missing, "checked": len(required), "missing": missing}))
    elif missing:
        print("Missing or empty: " + ", ".join(missing))
    else:
        print(f"All {len(required)} required variables are present.")
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())

"""Validate environment variables without printing their values."""
import argparse
import contextlib
import io
import json
import os
import re
import sys
from pathlib import Path

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
INLINE_COMMENT = re.compile(r"[ \t]#")


def _closing_quote_index(value):
    """Return the closing quote index, or None if missing, ignoring escapes."""
    quote = value[0]
    escaped = False
    for index, char in enumerate(value[1:], 1):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == quote:
            return index
    return None


def _text_lines(source):
    """Normalize conventional line endings on a text-only input stream."""
    for index, line in enumerate(source):
        line.encode("utf-8", errors="strict")
        if index == 0:
            line = line.removeprefix("\ufeff")
        # StringIO and other text-only streams may not translate bare CR.
        yield from line.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n").split("\n")


@contextlib.contextmanager
def _contract_lines(path):
    if path != "-":
        with Path(path).open(encoding="utf-8-sig", newline=None) as source:
            yield source
        return
    # Decode CLI stdin as strict UTF-8 irrespective of the process locale.
    # Detach instead of closing the caller's underlying input stream.
    source = getattr(sys.stdin, "buffer", None)
    if source is not None:
        stream = io.TextIOWrapper(source, encoding="utf-8-sig", errors="strict", newline=None)
        try:
            yield stream
        finally:
            stream.detach()
    else:
        yield _text_lines(sys.stdin)


def read_names(path):
    names = []
    seen = set()
    # Stream conventional LF, CRLF and CR lines without retaining ignored values.
    with _contract_lines(path) as lines:
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("export ", "export\t")):
                line = line[7:].lstrip()
            declaration, separator, value = line.partition("=")
            # A whitespace-delimited comment on a bare name can contain
            # arbitrary text (including "="). Ignore it before checking values.
            comment = INLINE_COMMENT.search(declaration)
            if comment:
                declaration = declaration[:comment.start()]
                separator = value = ""
            name = declaration.strip()
            if not NAME.fullmatch(name):
                raise ValueError(f"{path}:{number}: invalid variable name")
            value = value.lstrip()
            # Reject unsupported multiline values before their continuation can be
            # interpreted as a variable name and printed in a missing-name report.
            if separator and value.startswith(("'", '"')):
                closing = _closing_quote_index(value)
                if closing is None:
                    raise ValueError(f"{path}:{number}: unterminated quoted value")
                # A quoted dotenv value is followed only by whitespace or a
                # comment. Reject concatenated/shell-style quoted fragments
                # before a subsequent multiline fragment can leak as a name.
                suffix = value[closing + 1:].lstrip()
                if suffix and not suffix.startswith("#"):
                    raise ValueError(f"{path}:{number}: unexpected content after quoted value")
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

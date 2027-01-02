import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

import envcontract


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'contract'

    def test_parse_and_deduplicate(self):
        self.path.write_text('# notes\nFOO=example\nBAR\nFOO\n', encoding='utf-8')
        self.assertEqual(envcontract.read_names(self.path), ['FOO', 'BAR'])

    def test_large_contract_keeps_first_seen_order(self):
        names = [f"KEY_{index}" for index in range(10000)]
        self.path.write_text("\n".join(names + list(reversed(names))), encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), names)

    def test_stream_large_ignored_values(self):
        # The same name repeated with long values should not allocate the
        # entire contract. Generate the fixture before measuring allocations.
        with self.path.open("w", encoding="utf-8") as output:
            for _ in range(4096):
                output.write("KEY=" + "x" * 4096 + "\n")
        tracemalloc.start()
        try:
            self.assertEqual(envcontract.read_names(self.path), ["KEY"])
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 2 * 1024 * 1024)

    def test_binary_stdin_stream_remains_open(self):
        raw = io.BytesIO(b"\xef\xbb\xbfKEY=ignored\rNEXT\r\nLAST\n")
        stream = io.TextIOWrapper(raw, encoding="latin-1")
        try:
            with patch("sys.stdin", stream):
                self.assertEqual(envcontract.read_names("-"), ["KEY", "NEXT", "LAST"])
            self.assertFalse(raw.closed)
        finally:
            stream.close()

    def test_text_only_stdin_mixed_line_endings_and_line_numbers(self):
        with patch("sys.stdin", io.StringIO("ONE\rTWO\r\nTHREE\nBAD NAME=secret")):
            with self.assertRaisesRegex(ValueError, ":4: invalid variable name"):
                envcontract.read_names("-")

    def test_export_and_bom(self):
        self.path.write_text("\ufeffexport API_KEY=example\n", encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["API_KEY"])

    def test_standard_input(self):
        with patch("sys.stdin", io.StringIO("export FOO=placeholder\n")):
            self.assertEqual(envcontract.read_names("-"), ["FOO"])

    def test_standard_input_bom(self):
        with patch("sys.stdin", io.StringIO("\ufeffFOO=placeholder\n")):
            self.assertEqual(envcontract.read_names("-"), ["FOO"])

    def test_cli_requires_utf8_from_file_and_stdin(self):
        script = Path(envcontract.__file__).resolve()
        raw = b"KEY=fictional-value\xff\n"
        self.path.write_bytes(raw)
        for encoding in ("utf-8:surrogateescape", "latin-1"):
            for contract in ("-", str(self.path)):
                with self.subTest(encoding=encoding, contract=contract):
                    env = dict(os.environ, KEY="present", PYTHONIOENCODING=encoding)
                    result = subprocess.run(
                        [sys.executable, str(script), contract, "--json"],
                        input=raw if contract == "-" else b"", env=env,
                        capture_output=True, check=False,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"contract must be valid UTF-8", result.stderr)
                    self.assertNotIn(b"fictional-value", result.stderr)
                    self.assertNotIn(b"0xff", result.stderr)

    def test_cli_stdin_utf8_bom_ignores_locale(self):
        script = Path(envcontract.__file__).resolve()
        raw = "\ufeffKEY=café\n".encode("utf-8")
        env = dict(os.environ, KEY="present", PYTHONIOENCODING="latin-1")
        result = subprocess.run(
            [sys.executable, str(script), "-", "--json"], input=raw,
            env=env, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"ok": True, "checked": 1, "missing": []})

    def test_text_only_stdin_rejects_surrogate(self):
        output = io.StringIO()
        error = io.StringIO()
        with patch("sys.stdin", io.StringIO("KEY=fictional-value\udcff\n")), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            self.assertEqual(envcontract.main(["-"]), 2)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("contract must be valid UTF-8", error.getvalue())
        self.assertNotIn("fictional-value", error.getvalue())
        self.assertNotIn("dcff", error.getvalue())

    def test_export_with_horizontal_whitespace(self):
        self.path.write_text("export\tFOO=placeholder\nexport \t BAR\n", encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["FOO", "BAR"])

    def test_ignored_values_do_not_become_declarations(self):
        for separator in ("\u2028", "\u2029", "\u0085", "\x0b", "\x0c", "\x1c"):
            with self.subTest(separator=separator):
                raw = f"KEY=placeholder{separator}SYNTHETIC_SUFFIX\r\nNEXT\rLAST"
                self.path.write_bytes(raw.encode("utf-8"))
                self.assertEqual(envcontract.read_names(self.path), ["KEY", "NEXT", "LAST"])
                stdout = io.StringIO()
                with patch("sys.stdin", io.StringIO(raw)), \
                     patch.dict(os.environ, {"KEY": "yes", "NEXT": "yes", "LAST": "yes"}, clear=True), \
                     contextlib.redirect_stdout(stdout):
                    self.assertEqual(envcontract.main(["-", "--json"]), 0)
                self.assertEqual(json.loads(stdout.getvalue()), {"ok": True, "checked": 3, "missing": []})
                self.assertNotIn("SYNTHETIC_SUFFIX", stdout.getvalue())

    def test_unterminated_quoted_values_fail_closed(self):
        for quote in ("'", '"'):
            raw = f"API_KEY={quote}fictional-value\nSYNTHETIC_PRIVATE_FRAGMENT\n"
            self.path.write_text(raw, encoding="utf-8")
            for path in (str(self.path), "-"):
                for flags in ([], ["--json"]):
                    with self.subTest(quote=quote, path=path, flags=flags), \
                         patch("sys.stdin", io.StringIO(raw)), \
                         patch.dict(os.environ, {"API_KEY": "present"}, clear=True), \
                         contextlib.redirect_stdout(io.StringIO()) as output, \
                         contextlib.redirect_stderr(io.StringIO()) as error:
                        self.assertEqual(envcontract.main([path, *flags]), 2)
                        self.assertEqual(output.getvalue(), "")
                        self.assertIn(":1: unterminated quoted value", error.getvalue())
                        self.assertNotIn("SYNTHETIC_PRIVATE_FRAGMENT", error.getvalue())
                        self.assertNotIn("fictional-value", error.getvalue())

    def test_trailing_content_after_quoted_value_fails_closed(self):
        script = Path(envcontract.__file__).resolve()
        for raw in (
            b'KEY="closed""unfinished\nSYNTHETIC_PRIVATE_FRAGMENT\n',
            b"KEY='closed' 'unfinished\nSYNTHETIC_PRIVATE_FRAGMENT\n",
            b'KEY="closed"unexpected\nSYNTHETIC_PRIVATE_FRAGMENT\n',
        ):
            self.path.write_bytes(raw)
            for contract in ("-", str(self.path)):
                with self.subTest(raw=raw, contract=contract):
                    result = subprocess.run(
                        [sys.executable, str(script), contract, "--json"],
                        input=raw if contract == "-" else b"",
                        capture_output=True, check=False,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b":1: unexpected content after quoted value", result.stderr)
                    self.assertNotIn(b"SYNTHETIC_PRIVATE_FRAGMENT", result.stderr)
                    self.assertNotIn(b"unfinished", result.stderr)
                    self.assertNotIn(b"unexpected\n", result.stderr)

    def test_quoted_value_allows_whitespace_and_comments_after_closing_quote(self):
        raw = 'KEY="closed"#comment with unmatched quote "' + "\n"
        raw += "NEXT='closed'  # note='not a value" + "\n"
        raw += 'LAST="closed"   ' + "\n"
        self.path.write_text(raw, encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["KEY", "NEXT", "LAST"])

    def test_single_line_quoted_values_are_ignored(self):
        raw = r'A="one \" two" # comment' + "\n" + r"B='two \' words'" + "\nC=unquoted\n"
        self.path.write_text(raw, encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["A", "B", "C"])

    def test_bare_names_with_inline_comments(self):
        raw = ("ONE # notes\nexport TWO\t# documentation\n"
               "THREE # note about OTHER=example\n"
               'FOUR # comment with a quote ="not a value\n'
               "ONE # duplicate\nNEXT=ignored # value comment\n")
        self.path.write_text(raw, encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["ONE", "TWO", "THREE", "FOUR", "NEXT"])
        with patch("sys.stdin", io.StringIO(raw)):
            self.assertEqual(envcontract.read_names("-"), ["ONE", "TWO", "THREE", "FOUR", "NEXT"])

    def test_cli_bare_comments_do_not_enter_reports(self):
        script = Path(envcontract.__file__).resolve()
        raw = b"REQUIRED # private-notes = synthetic-secret\nMISSING # owner=fictional\n"
        self.path.write_bytes(raw)
        env = dict(os.environ, REQUIRED="present")
        env.pop("MISSING", None)
        for contract in ("-", str(self.path)):
            with self.subTest(contract=contract):
                result = subprocess.run(
                    [sys.executable, str(script), contract, "--json"],
                    input=raw if contract == "-" else b"", env=env,
                    capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"ok": False, "checked": 2, "missing": ["MISSING"]})
                self.assertEqual(result.stderr, b"")

    def test_inline_comment_does_not_hide_invalid_name_or_value(self):
        for raw in ("BAD NAME # comment", "KEY#comment", 'KEY="unterminated # comment'):
            with self.subTest(raw=raw), patch("sys.stdin", io.StringIO(raw)):
                with self.assertRaises(ValueError):
                    envcontract.read_names("-")

    def test_invalid_name_reports_line_without_contents(self):
        self.path.write_text('GOOD\nBAD NAME=secret\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, ':2: invalid variable name') as error:
            envcontract.read_names(self.path)
        self.assertNotIn('secret', str(error.exception))

    def test_empty_values(self):
        self.assertEqual(envcontract.check(['A', 'B'], {'A': ''}), ['A', 'B'])
        self.assertEqual(envcontract.check(['A', 'B'], {'A': ''}, True), ['B'])

    def test_json_and_secret_redaction(self):
        self.path.write_text('API_KEY\nMISSING\n', encoding='utf-8')
        output = io.StringIO()
        with patch.dict(os.environ, {'API_KEY': 'private-value'}, clear=True), contextlib.redirect_stdout(output):
            self.assertEqual(envcontract.main([str(self.path), '--json']), 1)
        self.assertEqual(json.loads(output.getvalue()), {'ok': False, 'checked': 2, 'missing': ['MISSING']})
        self.assertNotIn('private-value', output.getvalue())

    def test_optional_names(self):
        self.path.write_text("REQUIRED\nOPTIONAL\n", encoding="utf-8")
        output = io.StringIO()
        with patch.dict(os.environ, {"REQUIRED": "yes"}, clear=True), contextlib.redirect_stdout(output):
            self.assertEqual(envcontract.main([str(self.path), "--optional", "OPTIONAL", "--json"]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "checked": 1, "missing": []})

    def test_unknown_optional_fails(self):
        self.path.write_text("REQUIRED\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(envcontract.main([str(self.path), "--optional", "TYPO"]), 2)
        self.assertIn("TYPO", error.getvalue())

    def test_invalid_optional_does_not_echo_value(self):
        self.path.write_text("REQUIRED\n", encoding="utf-8")
        for arg in ("REQUIRED=synthetic-secret", "", "BAD NAME"):
            with self.subTest(arg=arg), contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(envcontract.main([str(self.path), "--optional", arg]), 2)
                self.assertIn("invalid optional variable name", error.getvalue())
                if arg:
                    self.assertNotIn(arg, error.getvalue())

    def test_missing_file(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(envcontract.main([str(self.path)]), 2)

    def test_success(self):
        self.path.write_text('KEY\n', encoding='utf-8')
        with patch.dict(os.environ, {'KEY': 'value'}, clear=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(envcontract.main([str(self.path)]), 0)


if __name__ == '__main__':
    unittest.main()

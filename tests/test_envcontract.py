import contextlib
import io
import json
import os
import tempfile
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

    def test_export_and_bom(self):
        self.path.write_text("\ufeffexport API_KEY=example\n", encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["API_KEY"])

    def test_standard_input(self):
        with patch("sys.stdin", io.StringIO("export FOO=placeholder\n")):
            self.assertEqual(envcontract.read_names("-"), ["FOO"])

    def test_standard_input_bom(self):
        with patch("sys.stdin", io.StringIO("\ufeffFOO=placeholder\n")):
            self.assertEqual(envcontract.read_names("-"), ["FOO"])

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

    def test_single_line_quoted_values_are_ignored(self):
        raw = r'A="one \" two" # comment' + "\n" + r"B='two \' words'" + "\nC=unquoted\n"
        self.path.write_text(raw, encoding="utf-8")
        self.assertEqual(envcontract.read_names(self.path), ["A", "B", "C"])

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

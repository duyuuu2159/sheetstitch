import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from sheetstitch import Input, Rules, SheetError, compare
from sheetstitch.cli import _publish
from sheetstitch.report import render


def invoke(*args):
    return subprocess.run([sys.executable, "-m", "sheetstitch", *args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)


class Publishing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.left = self.folder / "左.csv"
        self.right = self.folder / "右.TSV"
        self.rules = self.folder / "rules.json"
        self.left.write_text("编号,v\n001,1.00\n", encoding="utf-8-sig")
        self.right.write_text("price\tid\n1.01\t001\n", encoding="utf-16")
        self.rules.write_text('{"keys":["编号"],"map":{"编号":"id","v":"price"},'
                              '"decimals":{"v":"0.01"}}', encoding="utf-8-sig")
        self.args = self.left, self.right, "--rules", self.rules

    def test_real_command_utf_16_tsv_and_json(self):
        result = invoke(*self.args, "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["summary"]["within_tolerance"], 1)
        self.assertEqual(result.stderr, b"")

    def test_fail_on_tolerance_keeps_report_and_fails_gate(self):
        result = invoke(*self.args, "--format", "json", "--fail-on-tolerance")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"tolerance matches present", result.stderr)
        self.assertEqual(json.loads(result.stdout)["summary"]["within_tolerance"], 1)
        self.assertIn("容差内差异", result.stderr.decode())
        self.assertEqual(result.stdout, invoke(*self.args, "--format", "json").stdout)

    def test_strict_private_output_remains_complete_and_exact_values_pass(self):
        args = (*self.args, "--format", "json", "--private", "--lang", "en")
        output = self.folder / "strict.json"
        strict = invoke(*args, "--fail-on-tolerance", "-o", output)
        self.assertEqual((strict.returncode, strict.stdout), (1, b""))
        self.assertEqual(output.read_bytes(), invoke(*args).stdout)
        self.assertIn(b"tolerance matches present", strict.stderr)
        self.assertNotIn(b"001", strict.stderr)
        self.right.write_text("price\tid\n1.00\t001\n", encoding="utf-16")
        exact = invoke(*args, "--fail-on-tolerance")
        self.assertEqual((exact.returncode, exact.stderr), (0, b""))

    def test_inline_rules_equivalent(self):
        r1 = invoke(*self.args, "-f", "json")
        r2 = invoke(self.left, self.right, "--key", "编号", "--map", "编号=id",
                    "--map", "v=price", "--decimal", "v=0.01", "-f", "json")
        self.assertEqual(r2.returncode, 0)
        self.assertEqual(r1.stdout, r2.stdout)

    def test_nfc_flag_matches_equivalent_unicode_keys(self):
        self.left.write_text("id,value\né,old\n", encoding="utf-8")
        self.right.write_text("id\tvalue\ne\u0301\tnew\n", encoding="utf-8")

        plain = invoke(self.left, self.right, "--key", "id", "--format", "json")
        self.assertEqual(plain.returncode, 1, plain.stderr)
        raw = json.loads(plain.stdout)
        self.assertEqual(raw["summary"]["missing"], 1)
        self.assertEqual(raw["summary"]["added"], 1)
        self.assertFalse(raw["nfc"])

        normalized = invoke(
            self.left, self.right, "--key", "id", "--nfc", "--format", "json"
        )
        self.assertEqual(normalized.returncode, 1, normalized.stderr)
        report = json.loads(normalized.stdout)
        self.assertTrue(report["nfc"])
        self.assertEqual(report["summary"]["missing"], 0)
        self.assertEqual(report["summary"]["added"], 0)
        self.assertEqual(report["summary"]["changed"], 1)
        self.assertEqual(report["details"][0]["status"], "changed")

    def test_nfc_does_not_merge_duplicate_business_records(self):
        self.left.write_text("id,v\né,1\ne\u0301,2\n", encoding="utf-8")
        self.right.write_text("id\tv\né\t1\n", encoding="utf-8")
        args = (self.left, self.right, "-k", "id", "--nfc", "-f", "json")
        result = invoke(*args)
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["summary"]["conflict"], 1)
        self.assertEqual(report["details"][0]["left_lines"], [2, 3])
        self.assertEqual(report["details"][0]["status"], "conflict")
        self.rules.write_text('{"keys":["id"],"nfc":true}', encoding="utf-8")
        self.assertEqual(result.stdout, invoke(*self.args, "-f", "json").stdout)
        mixed = invoke(*self.args, "--nfc")
        self.assertEqual(mixed.returncode, 2)
        self.assertIn("不要再传行内规则", mixed.stderr.decode())

    def test_language_does_not_change_machine_formats(self):
        self.assertIn("需要复核", invoke("--demo").stdout.decode())
        self.assertIn('<html lang="zh">', invoke("--demo", "-f", "html").stdout.decode())
        for fmt in ("json", "csv"):
            self.assertEqual(invoke("--demo", "-f", fmt).stdout,
                             invoke("--demo", "-f", fmt, "--lang", "en").stdout)

    def test_localized_column_count_hint_without_raw_content(self):
        self.right.write_text("price\tid\nPRIVATE\n", encoding="utf-8")
        result = invoke(*self.args, "--private")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn("右表第 2 行：应有 2 列，实际 1 列", result.stderr.decode())
        self.assertIn(b"--right-sep", result.stderr)
        self.assertNotIn(b"PRIVATE", result.stderr)
        self.assertNotIn(str(self.right).encode(), result.stderr)

    def test_encoding_hint_is_side_specific(self):
        self.left.write_bytes(b"id,v\n1,\xff\n")
        result = invoke(*self.args)
        self.assertEqual(result.returncode, 2)
        self.assertIn("左表：编码无效", result.stderr.decode())
        self.assertIn(b"--left-encoding", result.stderr)
        self.assertNotIn(str(self.left).encode(), result.stderr)

    def test_lazy_decode_after_many_lines_identifies_the_actual_side(self):
        good = b"id,v\nx,1\n"
        bad = b"id,v\n" + b"x,1\n" * 4096 + b"y,\xff\n"
        for side, sources in (("left", (bad, good)), ("right", (good, bad))):
            with self.subTest(side=side), self.assertRaisesRegex(
                SheetError, f"^{side}: invalid text encoding"
            ):
                compare(Input(sources[0]), Input(sources[1]), Rules(("id",)))

    def test_demo_is_bundled_and_localized(self):
        for lang, marker in (("en", "Review required"), ("zh", "需要复核")):
            result = invoke("--demo", "--lang", lang)
            self.assertEqual(result.returncode, 1)
            self.assertIn(marker, result.stdout.decode())
            self.assertIn("0.51", result.stdout.decode())
        demo = invoke("--demo", "-f", "json")
        report = json.loads(demo.stdout)
        self.assertEqual(report["summary"]["issues"], 4)
        self.assertEqual(report["summary"]["keys"], 6)
        self.assertEqual(demo.stdout, invoke("--demo", "-f", "json").stdout)

    def test_invalid_invocations_never_echo_arguments(self):
        for argv in (("--argument-CONFIDENTIAL",), ("--demo", "--key", "CONFIDENTIAL"),
                     ("--demo", "--limit", "-1"), ("--demo", "-f", "CONFIDENTIAL"),
                     (*self.args, "--key", "CONFIDENTIAL"), ("CONFIDENTIAL", "missing", "-k", "id")):
            with self.subTest(argv=argv):
                result = invoke(*argv, "--private")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertNotIn(b"CONFIDENTIAL", result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_private_errors_omit_raw_data(self):
        self.left.write_text("编号,v\nSECRET,CONFIDENTIAL\n", encoding="utf-8")
        result = invoke(*self.args, "--private")
        self.assertEqual(result.returncode, 2)
        self.assertIn("左表第 2 行第 2 列", result.stderr.decode())
        english = invoke(*self.args, "--private", "--lang", "en")
        self.assertIn(b"left line 2, column 2", english.stderr)
        self.assertNotIn(b"CONFIDENTIAL", result.stderr)
        self.assertNotIn(b"SECRET", result.stderr)

    def test_no_clobber_existing_files_hardlinks_or_inputs(self):
        target = self.folder / "report.html"
        target.write_bytes(b"keep")
        linked = self.folder / "hard"
        os.link(self.left, linked)
        for path in (self.left, self.right, self.rules, target, linked):
            original = path.read_bytes()
            result = invoke(*self.args, "-o", path)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.folder.glob("*.partial")), [])

    def test_no_clobber_dangling_symlink(self):
        target = self.folder / "dangling"
        try:
            target.symlink_to(self.folder / "not-here")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(SheetError):
            _publish(target, b"keep")
        self.assertTrue(target.is_symlink())
        self.assertFalse((self.folder / "not-here").exists())

    def test_concurrent_publish_has_one_winner(self):
        target = self.folder / "final"
        def attempt(n: int):
            try:
                _publish(target, str(n).encode() * 400)
                return n
            except SheetError:
                return None
        with ThreadPoolExecutor(max_workers=5) as pool:
            winners = [n for n in pool.map(attempt, range(25)) if n is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(target.read_bytes(), str(winners[0]).encode() * 400)
        self.assertEqual(list(self.folder.glob("*.partial")), [])

    def test_failed_flush_does_not_install_partial_file(self):
        path = self.folder / "report.txt"
        with patch("sheetstitch.cli.os.fsync", side_effect=OSError), self.assertRaises(SheetError):
            _publish(path, b"hello")
        self.assertFalse(path.exists())
        self.assertEqual(list(self.folder.glob("*.partial")), [])

    def test_invalid_input_leaves_no_report(self):
        path = self.folder / "report.json"
        self.left.write_bytes(b"\x00")
        result = invoke(*self.args, "-o", path)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(path.exists())

    def test_review_exit_still_publishes_a_complete_report(self):
        path = self.folder / "result.json"
        result = invoke("--demo", "--format", "json", "-o", path)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(path.read_bytes())["summary"]["issues"], 4)


class Rendering(unittest.TestCase):
    def test_private_reports_drop_entire_data_tree(self):
        a = Input(b"HEADER,CONFIDENTIAL\nSECRET,BEFORE\n")
        b = Input(b"HEADER,CONFIDENTIAL\nSECRET,AFTER\n")
        report = compare(a, b, Rules(("HEADER",)), private=True)
        self.assertEqual(set(report), {"schema", "private", "ok", "summary"})
        self.assertEqual(report["summary"]["changed"], 1)
        for fmt in ("text", "csv", "html", "json"):
            for marker in ("SECRET", "CONFIDENTIAL", "HEADER", "BEFORE", "AFTER"):
                self.assertNotIn(marker, render(report, fmt))

    def test_csv_formula_like_values_are_json_encoded(self):
        for raw in ("=1+1", "+1", "-5", "@SUM(1)", "\t=1", "　=9", "＋９", "0012345"):
            a = Input(f"id,=1+1\n{raw},{raw}\n".encode())
            b = Input(f"id,=1+1\n{raw},other\n".encode())
            report = compare(a, b, Rules(("id",)))
            data = render(report, "csv")
            self.assertTrue(data.startswith("\ufeff"))
            table = list(csv.reader(io.StringIO(data[1:])))
            for row in table:
                self.assertEqual(len(row), 11)
                for field in row:
                    self.assertFalse(field.lstrip().startswith(("=", "+", "-", "@", "＋")))
            self.assertEqual(json.loads(table[-1][6]), raw)

    def test_html_and_terminal_encode_untrusted_content(self):
        raw = "<script>alert(1)</script>&\x1b[2J\u202e"
        report = compare(Input(f"id,v\nx,{raw}\n".encode()), Input(b"id,v\nx,new\n"), Rules(("id",)))
        html = render(report, "html")
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script", html)
        self.assertIn("default-src 'none'", html)
        for fmt in ("html", "text", "csv"):
            out = render(report, fmt)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\u202e", out)
        self.assertEqual(json.loads(render(report, "json"))["details"][0]["cells"][0]["before"], raw)

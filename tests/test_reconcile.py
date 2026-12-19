import csv
import io
import json
import random
import unittest
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction

from sheetstitch import Input, Rules, SheetError, compare
from sheetstitch.rules import canonical, fixed


def reconcile(a: str, b: str, rules: Rules = Rules(("id",)), **kwargs) -> dict:
    return compare(Input(a.encode()), Input(b.encode()), rules, **kwargs)


class Reconciliation(unittest.TestCase):
    def test_composite_keys_are_tuples_not_joined_or_numeric(self):
        a = "x,y,z\na,b|c,1\na|b,c,2\n001,h,3\n1,h,4\n"
        b = "z,品号,单号\n4,h,1\n2,c,a|b\n3,h,001\n1,b|c,a\n"
        result = reconcile(a, b, Rules(("x", "y"), (("x", "单号"), ("y", "品号"))))
        self.assertEqual(result["summary"]["exact"], 4)
        self.assertTrue(result["ok"])

    def test_conflict_both_sides_does_not_pair(self):
        result = reconcile("id,n\na,1\na,1\nb,4\nb,4\n", "id,n\na,1\na,2\na,3\n")
        self.assertEqual(result["summary"]["keys"], 2)
        self.assertEqual(result["summary"]["conflict"], 2)
        self.assertEqual(result["summary"]["missing"], 0)
        self.assertEqual(result["details"][0]["left_lines"], [2, 3])
        self.assertEqual(result["details"][0]["right_lines"], [2, 3, 4])
        self.assertNotIn("cells", result["details"][0])
        self.assertEqual(result["details"][1]["right_lines"], [])

    def test_priority_is_independent_of_file_order_and_limit(self):
        a = "id\nc\nb\na\nz\nz\n"
        b = "id\nd\n"
        report = reconcile(a, b)
        cut = reconcile(a, b, limit=2)
        self.assertEqual(cut["summary"], report["summary"])
        self.assertEqual(cut["details"], report["details"][:2])
        self.assertEqual([item["key"]["id"] for item in report["details"]], list("zabcd"))
        self.assertEqual(cut["omitted"], 3)
        self.assertEqual(reconcile(a, b, limit=0)["omitted"], 5)
        self.assertFalse(cut["ok"])

    def test_header_only(self):
        result = reconcile("id\n", "id\n")
        self.assertTrue(result["ok"])
        self.assertEqual(result["summary"]["keys"], 0)

    def test_ignore_is_explicit_and_per_side(self):
        r = Rules(("id",), ignore_left=("audit",), ignore_right=("time",))
        result = reconcile("id,audit,x\na,secret,v\n", "x,time,id\nv,new,a\n", r)
        self.assertTrue(result["ok"])
        self.assertNotIn("secret", json.dumps(result))

    def test_exact_decimal_boundary_and_mixed_decision(self):
        r = Rules(("id",), decimals=(("cost", "0.01"),))
        a = "id,cost,flag\n1,0.1,A\n2,0.00,A\n3,0.01,A\n4,0.100,A\n"
        b = "id,cost,flag\n1,0.11,B\n2,-0.01,A\n3,-0.01,A\n4,0.1,A\n"
        result = reconcile(a, b, r)
        self.assertEqual(result["summary"]["changed"], 2)
        self.assertEqual(result["summary"]["within_tolerance"], 1)
        self.assertEqual(result["summary"]["exact"], 1)
        self.assertEqual(result["columns"][0]["net_delta"], "-0.02")
        self.assertEqual(result["columns"][0]["within_tolerance"], 2)
        self.assertEqual(result["details"][0]["cells"][0]["decision"], "within_tolerance")

    def test_plain_numbers_not_rounded_even_at_tiny_decimal_precision(self):
        high = "9" * 90
        r = Rules(("id",), decimals=(("v", ".0000000000000000001"),))
        with localcontext() as context:
            context.prec = 2
            result = reconcile(f"id,v\na,{high}.0000000000000000001\n",
                               f"id,v\na,{high}.0000000000000000002\n", r)
        self.assertTrue(result["ok"])
        self.assertEqual(result["columns"][0]["net_delta"], "0.0000000000000000001")

    def test_net_delta_excludes_missing_added_and_duplicate_rows(self):
        r = Rules(("id",), decimals=(("n", "0"),))
        result = reconcile("id,n\nA,1\nB,2\nB,2\nC,10\n", "id,n\nA,3\nB,4\nD,2\n", r)
        self.assertEqual(result["columns"][0]["net_delta"], "2")

    def test_decimal_rejects_invalid_values_on_unmatched_and_conflicting_rows(self):
        r = Rules(("id",), decimals=(("n", "0"),))
        for raw in ("NaN", "Inf", "1e4", "50 ", "", "1_000", "1.", ".", "4" * 129, "１２"):
            with self.subTest(raw=raw), self.assertRaisesRegex(SheetError, "left line 3, column 2"):
                reconcile(f"id,n\nA,1\nA,{raw}\n", "id,n\n", r)

    def test_decimal_property_against_fraction(self):
        rng = random.Random(147)
        for _ in range(700):
            x = f"{rng.randrange(-10000, 10000)}.{rng.randrange(10**20):020}"
            y = f"{rng.randrange(-10000, 10000)}.{rng.randrange(10**18):018}"
            delta = canonical(fixed(x) - fixed(y))
            self.assertEqual(Fraction(Decimal(delta)), Fraction(x) - Fraction(y))

    def test_nfc_only_by_explicit_request(self):
        lhs, rhs = "id,c\né,Café\n", "id,c\ne\u0301,Cafe\u0301\n"
        self.assertEqual(reconcile(lhs, rhs)["summary"]["issues"], 2)
        self.assertTrue(reconcile(lhs, rhs, Rules(("id",), nfc=True))["ok"])
        conflict = reconcile("id\né\ne\u0301\n", "id\né\n", Rules(("id",), nfc=True))
        self.assertEqual(conflict["summary"]["conflict"], 1)
        with self.assertRaises(SheetError):
            reconcile("id,é,e\u0301\n", "id,é\n", Rules(("id",), nfc=True))

    def test_quoted_multiline_data_and_physical_lines(self):
        a = 'id,x\r\n\r\n1,"a\r\nb,c"\r\n1,a\r\n'
        b = 'id,x\n1,"he said ""hi"""\n'
        item = reconcile(a, b)["details"][0]
        self.assertEqual(item["left_lines"], [3, 5])
        self.assertEqual(item["right_lines"], [2])

    def test_encodings_and_separators(self):
        for enc in ("utf-8-sig", "utf-16", "gb18030"):
            with self.subTest(enc=enc):
                a = Input("id;值\nA;图\n".encode(enc), "semicolon",
                          "gb18030" if enc == "gb18030" else "auto")
                b = Input("值\tid\n图\tA\n".encode(), "tab")
                self.assertTrue(compare(a, b, Rules(("id",)))["ok"])
        with self.assertRaises(SheetError):
            compare(Input(b"id\n\xff\n"), Input(b"id\n"), Rules(("id",)))

    def test_invalid_input_fails_closed(self):
        for left in ("", 'id\n"abc', "id,id\n1,2\n", "id,\na,b\n", "id,x\none\n",
                     "id,x\none,b,c\n", "id,x\n  ,data\n", "id,x\n1,ab\0c\n"):
            with self.subTest(left=left), self.assertRaises(SheetError):
                reconcile(left, "id,x\n")

    def test_unknown_duplicate_and_malformed_rules(self):
        for raw in ('{"keys":["id"],"mapp":{}}', '{"keys":0}', '{"keys":["id"],"nfc":1}',
                    '{"keys":[],"keys":["id"]}', '{"map":{"x":"y","x":"z"}}', '[]',
                    '{"keys":["id"],"decimals":{"x":0.01}}', '{"keys":["id"]'):
            with self.subTest(raw=raw), self.assertRaises(SheetError):
                Rules.from_json(raw)

    def test_invalid_schema_or_tolerance_not_silently_ignored(self):
        for rules in (Rules(()), Rules(("id", "id")), Rules(("absent",)),
                      Rules(("id",), mappings=(("x", "id"),)),
                      Rules(("id",), mappings=(("y", "x"),)),
                      Rules(("id",), decimals=(("id", "0"),)),
                      Rules(("id",), decimals=(("x", "-0.1"),)),
                      Rules(("id",), decimals=(("x", "0"), ("x", "1"))),
                      Rules(("id",), ignore_left=("id",)),
                      Rules(("id",), ignore_right=("z",))):
            with self.subTest(rules=rules), self.assertRaises(SheetError):
                reconcile("id,x\n", "id,x\n", rules)
        with self.assertRaises(SheetError):
            reconcile("id,x\n", "id,x,y\n")

    def test_randomized_partition_invariants(self):
        rng = random.Random(114)
        for _ in range(100):
            tables = [[rng.randrange(40) for _ in range(rng.randrange(85))] for _ in range(2)]
            left, right = [Counter(t) for t in tables]
            keys = sorted(set(left) | set(right))
            data = []
            for t in tables:
                out = io.StringIO(newline="")
                w = csv.writer(out)
                w.writerow(("id", "v"))
                w.writerows((i, rng.randrange(3)) for i in t)
                data.append(out.getvalue())
            report = reconcile(*data)
            s = report["summary"]
            self.assertEqual(s["keys"], len(keys))
            self.assertEqual(s["conflict"], sum(max(left[k], right[k]) > 1 for k in keys))
            self.assertEqual(s["issues"] + s["exact"] + s["within_tolerance"], len(keys))
            matched = s["exact"] + s["within_tolerance"] + s["changed"]
            self.assertEqual(matched + s["missing"] + s["conflict_left_rows"], s["left_rows"])
            self.assertEqual(matched + s["added"] + s["conflict_right_rows"], s["right_rows"])
            self.assertEqual(len(report["details"]), len(keys) - s["exact"])

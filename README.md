> **Development has moved.** [Open the maintained project](https://github.com/duyuuu2159/opensource-lab/tree/main/kits/sheetstitch). This repository preserves the original versions and history.

# SheetStitch

**Which orders disagree, by how much, and where should I look?**

[简体中文](README.zh-CN.md) · [Rules and wire format](CONTRACT.md) · [Example exports](src/sheetstitch/samples) · [MIT](LICENSE)

Match a ledger CSV against a warehouse TSV by business key, without uploading either. A duplicate is a review task, not permission to pick the first row. A one-cent variance at the tolerance boundary is visible but does not fail CI.

![A report showing six business keys, a column audit and four issues](examples/report-en.png)

## Run it in a minute

Python 3.11+; no third-party runtime dependencies. Install from a local checkout with `python -m pip install .` or install a prebuilt wheel without contacting an index:

~~~sh
python -m pip install --no-index ./dist/sheetstitch-1.0.0-py3-none-any.whl
sheetstitch --demo --lang en
sheetstitch --demo --lang en --format html --output review.html
~~~

Open `review.html` locally. The demo **intentionally returns 1**. Of six distinct keys, one is exact, one differs by an allowed 0.01, and four need attention:

| Decision | Key | Evidence |
| --- | --- | --- |
| Conflict | A-04 / 003 | Left lines 6 and 7, right line 5. Review all three, never pair automatically. |
| Missing | A-03 / 101 | Left line 5 has no right row. |
| Added | A-05 / 008 | Right line 6 has no left row. |
| Changed | A-02 / 702 | Amount 4.75 → 5.25 and state paid → packing. |

The amount column's **+0.51** net change is the sum of signed differences across unambiguous matches only. It includes the allowed cent. It does not invent a value for the duplicate or count missing rows as zero.

The CLI defaults to Simplified Chinese for text and HTML; use `--lang en` for English.
Neither language changes the JSON or CSV contract. For canonically equivalent
Unicode keys, pass `--nfc` with inline options or `"nfc": true` in the rules file,
never both. Newly colliding keys remain conflicts, not automatic matches.

## Use real exports

~~~sh
sheetstitch yesterday.csv today.csv -k warehouse -k sku --decimal units=0
sheetstitch orders.csv export.tsv -k order_id --map order_id=单号 --map amount=金额 --decimal amount=0.01
sheetstitch --help
~~~

Use repeated `-k` flags in order. Fields are **text** unless explicitly decimal, so SKU `001` and `1` remain distinct. The reference is always on the left. Column order may differ. Unexpected headers stop the run rather than silently dropping data.

CI jobs that must catch even tolerated drift can opt into strict mode:

~~~sh
sheetstitch orders.csv export.tsv -k order_id --decimal amount=0.01 --fail-on-tolerance --lang en
~~~

The report still labels those rows `within_tolerance`; strict mode only changes the
process result to exit `1` and writes a short diagnostic to stderr. This keeps the
machine-readable report useful while letting a release gate reject any drift.

From a checkout, run the same workflow as the demo with a reusable JSON contract:

~~~sh
sheetstitch src/sheetstitch/samples/ledger.csv src/sheetstitch/samples/warehouse.tsv --rules src/sheetstitch/samples/rules.json --format json
~~~

~~~json
{
  "keys": ["order_id", "sku"],
  "map": {
    "order_id": "单号", "sku": "商品", "units": "数量",
    "amount": "金额", "state": "状态"
  },
  "decimals": {"units": "0", "amount": "0.01"},
  "ignore_left": ["internal_ref"]
}
~~~

All rule names refer to the left, except map targets and `ignore_right`. Every nonignored field must map one-to-one. Use a JSON contract **or** inline alignment flags, not both.

## Reports and automation

- `--format text` (default) and `--format html` support `--lang en` and `--lang zh`. The HTML is self-contained and script-free.
- `--format json` returns the deterministic `sheetstitch/v1` contract. `--format csv` is an Excel-oriented review sheet: UTF-8 BOM, quoted fields, and JSON literals for user data. This is not a corrected import file.
- `--private` emits **only aggregate counters and status**, no keys, values, paths, column names, tolerances or line numbers. This is not differential privacy. Minimize access to the original files and shell history.
- `--limit N` caps detail groups, **not** validation, counts or exit status. Use `--private` rather than `--limit 0` to suppress column metadata.
- `-o PATH` stages a file next to the destination and never replaces an existing name. Supply a new name in an existing trusted local directory. Do not rely on a shell's `>` redirection for overwrite protection.

| Exit | Meaning |
| ---: | --- |
| 0 | All keys are exact or within tolerance (also both tables header-only). |
| 1 | Report complete; at least one conflict, missing, added or changed key. |
| 2 | Invalid arguments, input, rules or output. Not a reconciliation result. |

~~~python
from sheetstitch import Input, Rules, compare

result = compare(
    Input(b"id,n\n001,0.10\n"),
    Input(b"units\tcode\n0.11\t001\n", sep="tab"),
    Rules(keys=("id",), mappings=(("id", "code"), ("n", "units")),
          decimals=(("n", "0.01"),)),
)
assert result["ok"] and result["summary"]["within_tolerance"] == 1
~~~

## Boundaries

Use CSV/TSV exports, not native XLSX workbooks. No formulas or macros run. UTF-8 with or without BOM and BOM-marked UTF-16 are automatic. Use `--right-encoding gb18030` or `--left-sep semicolon` for other dialects. The reconciliation index and rendered report live in memory. Use trusted, appropriately sized inputs; this is not a streaming database or an untrusted-file sandbox. See [the contract](CONTRACT.md) for validation, precision, ordering and filesystem limits.

[Development and checks](CONTRIBUTING.md) · [Changes](CHANGELOG.md)

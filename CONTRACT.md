# SheetStitch v1 · contract

## Dialect and shape

The first nonblank CSV record is the header. A physically empty line is skipped, not an empty quoted field or a delimiter-only record. Lines start at 1 and refer to physical record starts, including after multiline cells. The parser uses Python `csv.reader` in strict mode with quotes `"` and doubled quotes. Its process field-size limit applies. A wrongly selected separator can look like a single-column file: check your keys. Auto separator means tab for files ending in `.tsv`, case insensitive, comma otherwise (also for bytes). Set each side explicitly with `--left-sep` / `--right-sep`: auto, comma, tab, semicolon, pipe.

Encoding choices on either side: auto (BOM-aware UTF-16 or UTF-8), utf-8 (optional BOM), utf-16 (requires BOM), gb18030, cp1252. UTF-32, undecodable input and embedded NUL are rejected. No Unicode compatibility folding, whitespace trimming or case conversion. Optional NFC normalizes names, keys and text comparison; displayed field values are the original input. If normalization collapses headers, the schema is rejected; if keys collapse, they become conflicts.

Every row must have header width. Every key component must contain non-whitespace. An empty text field is a value, not null. Do not assume a spreadsheet has preserved leading zeros: export as text upstream.

## Closed rules

Only these properties are valid in a UTF-8 JSON object. Duplicate properties, including inside maps, are rejected. Unknown or ignored references fail rather than becoming no-ops.

| Property | Type | Meaning |
| --- | --- | --- |
| keys | array of strings, required | Ordered distinct non-ignored left headers; at least one. |
| map | object of string pairs | Left header to right header. Unspecified names map to themselves. |
| decimals | object of string pairs | Left non-key field to inclusive nonnegative absolute tolerance. |
| ignore_left / ignore_right | arrays of strings | Columns excluded independently by source name. |
| nfc | boolean | Canonical Unicode normalization, off by default. |

The remaining columns must map bijectively, including the key. Duplicate/blank headers are rejected before ignoring columns. Use a rules file for names containing `=`. Inline mappings split at the first equals sign.

All numeric inputs and thresholds must match `[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)` in full and be at most 128 characters. Validation includes unmatched and duplicate groups. The integer grid uses 128 fractional places internally, not rounded decimal or binary floating point. Decimal comparisons ignore spelling differences such as `+01.00` versus `1`. Numeric deltas and tolerances are canonical strings (no exponent, negative zero or trailing fractional zeroes).

## Matching and classification

Index both files by the tuple of key components. Visit the union of keys once. For a key with counts (L, R):

1. Either count > 1: `conflict`, even if the other side is absent. Collect every source line on both sides without producing candidate pairs.
2. (1,0) or (0,1): `missing` or `added` respectively.
3. (1,1): Compare all aligned non-key columns. Text differs on inequality. Decimals differ when `abs(right - left) > tolerance`. A nonzero difference inside or on the boundary is reported as `within_tolerance`.
4. Any failed cell gives the group `changed` status, even if another cell was within tolerance. Otherwise any nonzero accepted difference gives `within_tolerance`, else `exact`.

`issues = conflict + missing + added + changed`. All six statuses partition the union of distinct keys. If `pairs = exact + within_tolerance + changed`, then `left_rows = pairs + missing + conflict_left_rows` and `right_rows = pairs + added + conflict_right_rows`. A numeric column's `net_delta` sums signed right-minus-left differences over these pairs only.

## Representations

JSON has `schema: "sheetstitch/v1"`, `private`, `ok` and `summary` (row counts, keys, all six decisions, row counts participating in conflicts, issues). In private mode these are the **only** top-level properties. Otherwise:

- `keys` is the mapping of ordered left keys to their right headers. `nfc` and `ignored` describe the contract.
- `columns` follows left field order and provides left and right names, tolerance (null for text), changed and within-tolerance cell counts, and net_delta for decimals.
- `details` omits exact matches. Each group has status, key by left name, left_lines and right_lines. Missing/added groups have values by left field name. Matched differences have cells with column, before, after, decision and decimal-only delta. Conflicts expose line lists, not arbitrarily selected values.
- Group order: conflict, missing, added, changed, within_tolerance; then lexicographic key tuples by Unicode code point. `--limit` clips this list; `omitted` counts non-exact groups not shown.
- Reports include no source paths, wall clock, locale-dependent timestamps or machine IDs. Different input row order changes physical source line numbers.

CSV has a summary record, one record per compared column and detail records (one per changed or tolerated cell for matched rows). Headers ending in `_json` contain JSON literals when applicable, including explicit quotes around strings. Blanks mean not applicable. UTF-8 BOM, CRLF records and quoting are intentional. Import as comma-delimited text; avoid automatic spreadsheet type coercion. Use JSON for long cells, exact machine round-trips and data exceeding spreadsheet display limits.

Text/HTML make control and Unicode formatting characters visible as escape sequences. HTML has a restrictive CSP with local embedded styling. JSON preserves values, so treat downstream rendering as untrusted. Report language applies only to text and HTML. Diagnostics and help are in English.

## Resource and publication model

This is an in-memory sort over distinct keys following linear indexing of selected data. Memory is proportional to indexed input and retained/report output; `--limit` does not cap the input index. Use trusted inputs within local resource limits and do not modify them mid-run. This is not a snapshot, an anonymization scheme or a database transaction.

`--output` writes a temporary file in the destination directory, flushes it and publishes with a no-replacement rename on Windows or a hard link on POSIX. A destination that already exists, including a dangling symlink, is not replaced. POSIX filesystems must support hard links. Use an existing, trusted local directory. Cleanup after an abrupt process termination is not guaranteed; check for orphaned `.sheetstitch-*.partial` files. A crash after publication is not a durability guarantee. Standard output redirects are under the caller's control.

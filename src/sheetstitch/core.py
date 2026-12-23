"""Read rigorously, index by tuple, reconcile once per distinct business key."""

from __future__ import annotations

import codecs
import csv
import io
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import chain, islice
from pathlib import Path
from typing import Iterator, TextIO

from .rules import Layout, Rules, SheetError, canonical, fixed

SEPARATORS = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}
ENCODINGS = ("auto", "utf-8", "utf-16", "gb18030", "cp1252")
PRIORITY = ("conflict", "missing", "added", "changed", "within_tolerance")


@dataclass(frozen=True, slots=True)
class Input:
    """A file on disk or packaged bytes. TSV is inferred only from a .tsv suffix."""

    source: Path | str | bytes
    sep: str = "auto"
    encoding: str = "auto"

    @contextmanager
    def records(self, side: str) -> Iterator[Iterator[tuple[int, list[str]]]]:
        if self.encoding not in ENCODINGS or self.sep not in ("auto", *SEPARATORS):
            raise SheetError(f"{side}: unsupported encoding or separator")
        path = None if isinstance(self.source, bytes) else Path(self.source)
        sep = self.sep
        if sep == "auto":
            sep = "tab" if path and path.suffix.lower() == ".tsv" else "comma"
        try:
            with (io.BytesIO(self.source) if isinstance(self.source, bytes)
                  else Path(self.source).open("rb")) as raw:
                encoding = self.encoding
                if encoding == "auto":
                    head = raw.read(4)
                    raw.seek(0)
                    if head.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
                        raise SheetError(f"{side}: UTF-32 is unsupported")
                    encoding = ("utf-16" if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
                                else "utf-8")
                if encoding == "utf-8":
                    encoding = "utf-8-sig"
                with io.TextIOWrapper(raw, encoding=encoding, newline="") as stream:
                    yield _records(stream, SEPARATORS[sep], side)
        except UnicodeError:
            raise SheetError(f"{side}: invalid text encoding; check encoding option") from None
        except OSError:
            raise SheetError(f"{side}: cannot open or read input") from None


def _records(stream: TextIO, separator: str, side: str) -> Iterator[tuple[int, list[str]]]:
    reader = csv.reader(stream, delimiter=separator, strict=True)
    while True:
        line = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            return
        except UnicodeError:
            # Both input contexts are open. Attribute lazy decoding failures to
            # the reader being advanced, not the innermost (right-hand) context.
            raise SheetError(f"{side}: invalid text encoding; check encoding option") from None
        except OSError:
            raise SheetError(f"{side}: cannot open or read input") from None
        except csv.Error:
            raise SheetError(f"{side} line {line}: malformed record or field too long") from None
        if not cells:
            continue
        if any("\0" in cell for cell in cells):
            raise SheetError(f"{side} line {line}: unexpected NUL character")
        yield line, cells


@dataclass(slots=True)
class _Row:
    line: int
    fields: tuple[str, ...]
    numbers: tuple[int | None, ...]


Key = tuple[str, ...]
Groups = dict[Key, list[_Row]]


def _index(records: Iterator[tuple[int, list[str]]], width: int, side: str,
           layout: Layout, rules: Rules) -> Groups:
    groups: Groups = {}
    nk = len(layout.keys)
    positions = layout.left if side == "left" else layout.right
    for line, cells in records:
        if len(cells) != width:
            raise SheetError(f"{side} line {line}: expected {width} cells, got {len(cells)}")
        key = tuple(rules.normalize(cells[i]) for i in positions[:nk])
        if not all(part.strip() for part in key):
            raise SheetError(f"{side} line {line}: blank key component")
        fields = tuple(cells[i] for i in positions[nk:])
        numbers: list[int | None] = []
        for i, limit in enumerate(layout.tolerances):
            if limit is None:
                numbers.append(None)
            else:
                try:
                    numbers.append(fixed(fields[i]))
                except SheetError as err:
                    column = positions[nk + i] + 1
                    raise SheetError(f"{side} line {line}, column {column}: {err}") from None
        groups.setdefault(key, []).append(_Row(line, fields, tuple(numbers)))
    return groups


def _changes(a: _Row, b: _Row, layout: Layout, rules: Rules,
             stats: list[dict], net: list[int], private: bool) -> tuple[str, list[dict]]:
    status = "exact"
    cells = []
    for i, name in enumerate(layout.fields):
        before, after = a.fields[i], b.fields[i]
        limit = layout.tolerances[i]
        delta = None
        if limit is None:
            if rules.normalize(before) == rules.normalize(after):
                continue
            passed = False
        else:
            x, y = a.numbers[i], b.numbers[i]
            assert x is not None and y is not None
            delta = y - x
            if delta == 0:
                continue
            net[i] += delta
            passed = abs(delta) <= limit
        decision = "within_tolerance" if passed else "changed"
        stats[i][decision] += 1
        if not passed or status == "exact":
            status = decision
        if not private:
            cell = {"column": name, "before": before, "after": after, "decision": decision}
            if delta is not None:
                cell["delta"] = canonical(delta)
            cells.append(cell)
    return status, cells


def compare(left: Input, right: Input, rules: Rules, *,
            private: bool = False, limit: int | None = None) -> dict:
    """Return a JSON-compatible report. Never match a key duplicated on either side."""
    if limit is not None and (type(limit) is not int or limit < 0):
        raise SheetError("limit must be a non-negative integer")
    with left.records("left") as ls, right.records("right") as rs:
        lhs = next(ls, None)
        rhs = next(rs, None)
        if lhs is None or rhs is None:
            raise SheetError("both inputs must have a header")
        layout = rules.bind(lhs[1], rhs[1])
        a = _index(ls, len(lhs[1]), "left", layout, rules)
        b = _index(rs, len(rhs[1]), "right", layout, rules)

    summary = {
        "left_rows": sum(map(len, a.values())),
        "right_rows": sum(map(len, b.values())),
        "keys": 0, "exact": 0,
        **dict.fromkeys(PRIORITY, 0),
        "conflict_left_rows": 0, "conflict_right_rows": 0,
    }
    nk = len(layout.keys)
    stats = [
        {"left": name, "right": layout.targets[nk + i],
         "tolerance": None if eps is None else canonical(eps),
         "changed": 0, "within_tolerance": 0}
        for i, (name, eps) in enumerate(zip(layout.fields, layout.tolerances))
    ]
    net = [0] * len(stats)
    buckets: dict[str, list[dict]] = {kind: [] for kind in PRIORITY}
    for key in sorted(a.keys() | b.keys()):
        xs, ys = a.get(key, []), b.get(key, [])
        summary["keys"] += 1
        if len(xs) > 1 or len(ys) > 1:
            status = "conflict"
            summary["conflict_left_rows"] += len(xs)
            summary["conflict_right_rows"] += len(ys)
        elif not ys:
            status = "missing"
        elif not xs:
            status = "added"
        else:
            status, cells = _changes(xs[0], ys[0], layout, rules, stats, net, private)
        summary[status] += 1
        if private or status == "exact" or (limit is not None and len(buckets[status]) >= limit):
            continue
        item = {
            "status": status, "key": dict(zip(layout.keys, key)),
            "left_lines": [x.line for x in xs], "right_lines": [y.line for y in ys],
        }
        if status in ("changed", "within_tolerance"):
            item["cells"] = cells
        elif status in ("added", "missing"):
            item["values"] = dict(zip(layout.fields, (xs or ys)[0].fields))
        buckets[status].append(item)

    summary["issues"] = summary["keys"] - summary["exact"] - summary["within_tolerance"]
    report = {
        "schema": "sheetstitch/v1", "private": private, "ok": not summary["issues"],
        "summary": summary,
    }
    if private:
        return report
    for i, stat in enumerate(stats):
        if stat["tolerance"] is not None:
            stat["net_delta"] = canonical(net[i])
    cap = summary["keys"] if limit is None else min(summary["keys"], limit)
    details = list(islice(chain.from_iterable(buckets.values()), cap))
    report.update(
        nfc=rules.nfc, keys=dict(zip(layout.keys, layout.targets[:nk])),
        ignored={"left": list(rules.ignore_left), "right": list(rules.ignore_right)},
        columns=stats, details=details, omitted=summary["keys"] - summary["exact"] - len(details),
    )
    return report

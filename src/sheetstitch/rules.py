"""A compact, closed reconciliation contract and exact fixed-point arithmetic."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable


class SheetError(ValueError):
    """Expected user error; messages must not interpolate data or file paths."""


# Both sides use the same integer grid. The scale exceeds the largest accepted
# fractional part, so subtraction and comparison are exact even for huge inputs.
_PLACES = 128
_PLAIN = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")


def fixed(value: str) -> int:
    if len(value) > _PLACES or not _PLAIN.fullmatch(value):
        raise SheetError("expected a plain fixed-point number, at most 128 characters")
    units, _, fraction = value.lstrip("+-").partition(".")
    scaled = int(units + fraction.ljust(_PLACES, "0"))
    return -scaled if value.startswith("-") else scaled


def canonical(value: int) -> str:
    digits = str(abs(value)).zfill(_PLACES + 1)
    units = digits[:-_PLACES]
    fraction = digits[-_PLACES:].rstrip("0")
    return ("-" if value < 0 else "") + units + ("." + fraction if fraction else "")


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise SheetError("rules: repeated JSON property")
    return result


def _names(items: Iterable[str], label: str) -> tuple[str, ...]:
    if isinstance(items, str):
        raise SheetError(f"{label}: expected an array of names")
    names = tuple(items)
    for name in names:
        if not isinstance(name, str) or not name.strip() or "\0" in name:
            raise SheetError(f"{label}: invalid or empty column name")
        try:
            name.encode("utf-8")
        except UnicodeError:
            raise SheetError(f"{label}: invalid Unicode column name") from None
    if len(set(names)) != len(names):
        raise SheetError(f"{label}: duplicate column name")
    return names


@dataclass(frozen=True, slots=True)
class Layout:
    """Column positions in a canonical, left-oriented order."""

    keys: tuple[str, ...]
    fields: tuple[str, ...]
    targets: tuple[str, ...]
    left: tuple[int, ...]
    right: tuple[int, ...]
    tolerances: tuple[int | None, ...]


@dataclass(frozen=True, slots=True)
class Rules:
    """All names except map targets and ignore_right refer to the left input."""

    keys: tuple[str, ...]
    mappings: tuple[tuple[str, str], ...] = ()
    decimals: tuple[tuple[str, str], ...] = ()
    ignore_left: tuple[str, ...] = ()
    ignore_right: tuple[str, ...] = ()
    nfc: bool = False

    @classmethod
    def from_json(cls, raw: str) -> Rules:
        try:
            data = json.loads(raw, object_pairs_hook=_object)
        except SheetError:
            raise
        except (ValueError, RecursionError):
            raise SheetError("rules: invalid JSON") from None
        allowed = {"keys", "map", "decimals", "ignore_left", "ignore_right", "nfc"}
        if not isinstance(data, dict) or data.keys() - allowed:
            raise SheetError("rules: expected an object with known properties")
        for name in ("keys", "ignore_left", "ignore_right"):
            if not isinstance(data.get(name, []), list):
                raise SheetError(f"rules: {name} must be an array")
        for name in ("map", "decimals"):
            pairs = data.get(name, {})
            if not isinstance(pairs, dict) or not all(isinstance(v, str) for v in pairs.values()):
                raise SheetError(f"rules: {name} must map names to strings")
        if not isinstance(data.get("nfc", False), bool):
            raise SheetError("rules: nfc must be a boolean")
        return cls(
            keys=tuple(data.get("keys", ())),
            mappings=tuple(data.get("map", {}).items()),
            decimals=tuple(data.get("decimals", {}).items()),
            ignore_left=tuple(data.get("ignore_left", ())),
            ignore_right=tuple(data.get("ignore_right", ())),
            nfc=data.get("nfc", False),
        )

    def normalize(self, value: str) -> str:
        return unicodedata.normalize("NFC", value) if self.nfc else value

    def _columns(self, items: Iterable[str], label: str) -> tuple[str, ...]:
        return _names(map(self.normalize, _names(items, label)), label)

    def bind(self, left: list[str], right: list[str]) -> Layout:
        """Fail closed on schema drift; no implicit intersection or fuzzy joins."""
        lhs = self._columns(left, "left header")
        rhs = self._columns(right, "right header")
        keys = self._columns(self.keys, "keys")
        ignored_l = self._columns(self.ignore_left, "ignore_left")
        ignored_r = self._columns(self.ignore_right, "ignore_right")
        if not keys:
            raise SheetError("specify one or more key columns")
        if set(ignored_l) - set(lhs) or set(ignored_r) - set(rhs):
            raise SheetError("ignored column missing from input")
        used = set(lhs) - set(ignored_l)
        if set(keys) - used:
            raise SheetError("key missing or ignored in left input")
        compared = used - set(keys)
        fields = tuple(c for c in lhs if c in compared)
        sources = self._columns((a for a, _ in self.mappings), "map sources")
        targets = self._columns((b for _, b in self.mappings), "map targets")
        if set(sources) - used:
            raise SheetError("mapping refers to a missing or ignored left column")
        mapping = dict(zip(sources, targets))
        aligned = tuple(mapping.get(c, c) for c in keys + fields)
        if len(set(aligned)) != len(aligned) or set(aligned) != set(rhs) - set(ignored_r):
            raise SheetError("schemas do not align one-to-one; check map and ignore rules")
        numbers = self._columns((a for a, _ in self.decimals), "decimals")
        if set(numbers) - set(fields):
            raise SheetError("decimal rules require non-key, compared columns")
        limits = {}
        for name, (_, epsilon) in zip(numbers, self.decimals):
            if not isinstance(epsilon, str):
                raise SheetError("decimal tolerances must be strings")
            limit = fixed(epsilon)
            if limit < 0:
                raise SheetError("decimal tolerance must not be negative")
            limits[name] = limit
        pos_l = {c: i for i, c in enumerate(lhs)}
        pos_r = {c: i for i, c in enumerate(rhs)}
        return Layout(
            keys, fields, aligned,
            tuple(pos_l[c] for c in keys + fields),
            tuple(pos_r[c] for c in aligned),
            tuple(limits.get(c) for c in fields),
        )

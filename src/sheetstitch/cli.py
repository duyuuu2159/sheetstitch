"""Small adapter around the reconciliation API. CI result: 0 / 1 / 2."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from . import __version__
from .core import ENCODINGS, SEPARATORS, Input, compare
from .report import render
from .rules import Rules, SheetError


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse's default error can quote an untrusted or private argument.
        raise SheetError("invalid arguments; see sheetstitch --help")


def parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="sheetstitch", allow_abbrev=False,
        description="Reconcile two local CSV/TSV exports. No implicit pairing of duplicate keys.",
        epilog="Exit 0: balanced. 1: review required. 2: invalid invocation, input or output.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("left", nargs="?", type=Path, help="reference CSV/TSV")
    p.add_argument("right", nargs="?", type=Path, help="new CSV/TSV")
    p.add_argument("--demo", action="store_true", help="compare the bundled bilingual fixtures")
    config = p.add_argument_group("alignment (use a JSON contract or repeat these options)")
    config.add_argument("--rules", type=Path, help="UTF-8 JSON alignment and comparison rules")
    config.add_argument("-k", "--key", action="append", metavar="NAME", help="left key component")
    config.add_argument("--map", action="append", metavar="LEFT=RIGHT", help="rename a column")
    config.add_argument("--decimal", action="append", metavar="NAME=EPSILON",
                        help="nonnegative absolute tolerance, e.g. amount=0.01")
    for side in ("left", "right"):
        config.add_argument(f"--ignore-{side}", action="append", metavar="NAME",
                            help=f"explicitly exclude a {side} column")
        config.add_argument(f"--{side}-sep", choices=("auto", *SEPARATORS),
                            help="default: tab for .tsv, comma otherwise")
        config.add_argument(f"--{side}-encoding", choices=ENCODINGS, help="default: auto via BOM or UTF-8")
    config.add_argument("--nfc", action="store_true", help="compare Unicode in NFC form")
    output = p.add_argument_group("report")
    output.add_argument("-f", "--format", choices=("text", "json", "csv", "html"), default="text")
    output.add_argument("--lang", choices=("en", "zh"), default="en", help="text and HTML only")
    output.add_argument("--private", action="store_true", help="counts only, no keys or field metadata")
    output.add_argument(
        "--fail-on-tolerance", action="store_true",
        help="return 1 when any unique match is within a declared tolerance",
    )
    output.add_argument("--limit", type=int, help="max detail groups; all keys still count")
    output.add_argument("-o", "--output", type=Path, help="new file in an existing directory; no overwrites")
    return p


def _pairs(values: list[str] | None) -> tuple[tuple[str, str], ...]:
    pairs = []
    for raw in values or ():
        before, sep, after = raw.partition("=")
        if not sep or not before or not after:
            raise SheetError("expected NAME=VALUE")
        pairs.append((before, after))
    return tuple(pairs)


def _inputs(args: argparse.Namespace) -> tuple[Input, Input, Rules]:
    flags = (args.key, args.map, args.decimal, args.ignore_left, args.ignore_right, args.nfc)
    if args.demo:
        if any((*flags, args.left, args.right, args.rules, args.left_sep, args.right_sep,
                args.left_encoding, args.right_encoding)):
            raise SheetError("--demo accepts report options only")
        folder = files("sheetstitch").joinpath("samples")
        return (
            Input(folder.joinpath("ledger.csv").read_bytes()),
            Input(folder.joinpath("warehouse.tsv").read_bytes(), sep="tab"),
            Rules.from_json(folder.joinpath("rules.json").read_text(encoding="utf-8")),
        )
    if not args.left or not args.right:
        raise SheetError("provide LEFT RIGHT or use --demo")
    if args.rules:
        if any(flags):
            raise SheetError("choose either --rules or inline alignment options")
        try:
            rules = Rules.from_json(args.rules.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError):
            raise SheetError("cannot read UTF-8 rules file") from None
    else:
        rules = Rules(
            keys=tuple(args.key or ()), mappings=_pairs(args.map), decimals=_pairs(args.decimal),
            ignore_left=tuple(args.ignore_left or ()), ignore_right=tuple(args.ignore_right or ()),
            nfc=args.nfc,
        )
    return (
        Input(args.left, args.left_sep or "auto", args.left_encoding or "auto"),
        Input(args.right, args.right_sep or "auto", args.right_encoding or "auto"),
        rules,
    )


def _publish(path: Path, payload: bytes) -> None:
    """Stage privately, then publish atomically with no replacement window."""
    # On Windows an NTFS alternate stream is not an independent report file.
    if os.name == "nt":
        reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
        if reserved or ":" in str(path)[len(path.drive):]:
            raise SheetError("output requires a regular file name")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sheetstitch-",
                                         suffix=".partial", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        # rename never replaces an existing destination on Windows; on POSIX
        # link creates a new name or fails, including for dangling symlinks.
        if os.name == "nt":
            os.rename(temporary, path)
            temporary = None
        else:
            os.link(temporary, path)
    except FileExistsError:
        raise SheetError("output exists; choose a new file name") from None
    except OSError:
        raise SheetError("output: cannot create or publish file") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        report = compare(*_inputs(args), private=args.private, limit=args.limit)
        payload = render(report, args.format, args.lang).encode("utf-8")
        if args.output:
            _publish(args.output, payload)
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        if args.fail_on_tolerance and report["summary"]["within_tolerance"]:
            print("sheetstitch: tolerance matches present (--fail-on-tolerance)", file=sys.stderr)
            return 1
        return 0 if report["ok"] else 1
    except SheetError as err:
        print(f"sheetstitch: {err}", file=sys.stderr)
    except (OSError, UnicodeError, ValueError, OverflowError):
        print("sheetstitch: cannot read or write data", file=sys.stderr)
    return 2

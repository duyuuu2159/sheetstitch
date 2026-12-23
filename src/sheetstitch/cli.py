"""Small adapter around the reconciliation API. CI result: 0 / 1 / 2."""

from __future__ import annotations

import argparse
import os
import re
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
        description="按业务键核对两份本地 CSV/TSV；遇到重复键，保留来源行号交给人工复核。",
        epilog="退出码：0 对账通过；1 报告有效但需要复核；2 参数或文件错误。试用：sheetstitch --demo --private",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("left", nargs="?", type=Path, help="基准表 CSV/TSV")
    p.add_argument("right", nargs="?", type=Path, help="待核对表 CSV/TSV")
    p.add_argument("--demo", action="store_true", help="使用内置双表示例（故意含 4 个待复核键）")
    config = p.add_argument_group("对齐规则（JSON 或行内参数二选一）")
    config.add_argument("--rules", type=Path, help="UTF-8 JSON 规则文件；不可与 -k、--map、--nfc 等混用")
    config.add_argument("-k", "--key", action="append", metavar="NAME", help="左表业务键列，可重复指定组成复合键")
    config.add_argument("--map", action="append", metavar="LEFT=RIGHT", help="指定左右列名映射，如 order_id=单号")
    config.add_argument("--decimal", action="append", metavar="NAME=EPSILON",
                        help="非负绝对容差，例如 amount=0.01")
    for side in ("left", "right"):
        config.add_argument(f"--ignore-{side}", action="append", metavar="NAME",
                            help="明确忽略左表的一列" if side == "left" else "明确忽略右表的一列")
        config.add_argument(f"--{side}-sep", choices=("auto", *SEPARATORS),
                            help=".tsv 默认使用制表符，其他文件默认使用逗号")
        config.add_argument(f"--{side}-encoding", choices=ENCODINGS, help="默认识别 BOM，否则使用 UTF-8")
    config.add_argument("--nfc", action="store_true", help="按 Unicode NFC 比较组合字符，不去空格、不改变大小写")
    output = p.add_argument_group("报告与隐私")
    output.add_argument("-f", "--format", choices=("text", "json", "csv", "html"), default="text",
                        help="默认文本；JSON 和 CSV 协议不随语言改变")
    output.add_argument("--lang", choices=("en", "zh"), default="zh", help="文本、HTML 和错误提示语言（默认中文）")
    output.add_argument("--private", action="store_true", help="只显示汇总计数，隐藏业务键、字段、路径和原值")
    output.add_argument(
        "--fail-on-tolerance", action="store_true",
        help="存在容差内差异时也返回 1；不改变报告中的分类或数值",
    )
    output.add_argument("--limit", type=int, help="限制显示明细的组数，不影响全量统计")
    output.add_argument("-o", "--output", type=Path, help="保存到现有目录的新文件，禁止覆盖")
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


def _hint(message: str) -> str:
    """Only output fixed hints and validated numeric locations, never arguments or data."""
    location = re.fullmatch(r"(left|right)(?: line (\d+)(?:, column (\d+))?)?: (.+)", message)
    where = ""
    if location:
        side, line, column, message = location.groups()
        where = "左表" if side == "left" else "右表"
        if line:
            where += f"第 {line} 行"
        if column:
            where += f"第 {column} 列"
        if message == "invalid text encoding; check encoding option":
            return f"{where}：编码无效，请核对 --{side}-encoding，例如 gb18030"
        width = re.fullmatch(r"expected (\d+) cells, got (\d+)", message)
        if width:
            return (f"{where}：应有 {width[1]} 列，实际 {width[2]} 列，"
                    f"请检查引号和 --{side}-sep 分隔符")
        where += "："
    reasons = {
        "invalid arguments; see sheetstitch --help": "参数有误，请运行 sheetstitch --help 查看用法",
        "--demo accepts report options only": "--demo 只能配合报告选项，不能指定输入文件或对齐规则",
        "provide LEFT RIGHT or use --demo": "请提供左表和右表，或用 --demo 试跑内置示例",
        "choose either --rules or inline alignment options": "使用 --rules 时，请把业务键、映射和 nfc 等写入 JSON，不要再传行内规则",
        "expected NAME=VALUE": "--map 或 --decimal 需写成 名称=值，如 amount=0.01",
        "cannot read UTF-8 rules file": "无法读取规则文件，请检查路径和 UTF-8 编码",
        "both inputs must have a header": "两张表都须包含表头",
        "specify one or more key columns": "请用 -k 指定至少一个左表业务键，可重复指定多列",
        "key missing or ignored in left input": "指定的业务键不在左表中，或已被忽略，请核对 -k",
        "ignored column missing from input": "指定忽略的列不存在，请核对左右表列名",
        "mapping refers to a missing or ignored left column": "--map 的左表列不存在或被忽略",
        "schemas do not align one-to-one; check map and ignore rules": "左右表列未一一对应，请核对 --map、--ignore-left、--ignore-right 和分隔符",
        "decimal rules require non-key, compared columns": "--decimal 只能用于参与比较的非业务键列",
        "decimal tolerance must not be negative": "--decimal 的容差不能为负数",
        "expected a plain fixed-point number, at most 128 characters": "应为不超过 128 个字符的普通十进制数，不可含千位分隔符或科学计数法",
        "limit must be a non-negative integer": "--limit 必须是非负整数；仅看计数请用 --private",
        "cannot open or read input": "无法读取文件，请检查路径和权限",
        "UTF-32 is unsupported": "不支持 UTF-32，请另存为 UTF-8",
        "blank key component": "业务键不允许为空，请核对该行",
        "unexpected NUL character": "存在空字符，请核对文件编码",
        "malformed record or field too long": "记录格式错误或字段过长，请核对引号与分隔符",
        "output requires a regular file name": "输出目标必须是普通文件",
        "output exists; choose a new file name": "报告已存在，不会覆盖，请换一个新文件名",
        "output: cannot create or publish file": "无法保存报告，请确认目录已存在且有写入权限",
        "rules: invalid JSON": "规则 JSON 格式无效，请检查双引号与逗号",
        "rules: repeated JSON property": "规则 JSON 中存在重复属性",
        "rules: nfc must be a boolean": "规则 nfc 只能填写 true 或 false，不要加引号",
        "rules: decimals must map names to strings": "规则 decimals 的容差必须是字符串，例如 \"0.01\"",
        "rules: expected an object with known properties": "规则文件须为 JSON 对象，且只能含支持的属性",
    }
    if message in reasons:
        return where + reasons[message]
    if message.endswith(": duplicate column name"):
        return "列名重复，请检查表头、映射和 NFC 规范化后的重名列"
    if message.endswith(": invalid or empty column name"):
        return "列名不能为空，请核对表头和对齐规则"
    return "输入或对齐规则无效，请核对表头、业务键与 --rules 规则文件"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stderr, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    lang = "zh"
    try:
        args = parser().parse_args(argv)
        lang = args.lang
        report = compare(*_inputs(args), private=args.private, limit=args.limit)
        payload = render(report, args.format, args.lang).encode("utf-8")
        if args.output:
            _publish(args.output, payload)
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        if args.fail_on_tolerance and report["summary"]["within_tolerance"]:
            message = "tolerance matches present (--fail-on-tolerance)"
            if lang == "zh":
                message = "检测到容差内差异，严格模式要求复核：" + message
            print(f"sheetstitch: {message}", file=sys.stderr)
            return 1
        return 0 if report["ok"] else 1
    except SheetError as err:
        message = _hint(str(err)) if lang == "zh" else str(err)
        print(f"sheetstitch: {message}", file=sys.stderr)
    except (OSError, UnicodeError, ValueError, OverflowError):
        message = "无法读写数据，请检查编码与文件权限" if lang == "zh" else "cannot read or write data"
        print(f"sheetstitch: {message}", file=sys.stderr)
    return 2

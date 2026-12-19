"""Stable wire formats and offline reports. No path, hostname or clock metadata."""

from __future__ import annotations

import csv
import io
import json
import unicodedata
from html import escape
from importlib.resources import files

from .core import PRIORITY

_EN = {
    "pass": "Balanced", "fail": "Review required", "keys": "Business keys",
    "left_rows": "Left rows", "right_rows": "Right rows", "issues": "Issues",
    "exact": "Exact", "within_tolerance": "In tolerance", "changed": "Changed",
    "missing": "Missing", "added": "Added", "conflict": "Conflict",
    "conflict_left_rows": "Left rows in conflicts", "conflict_right_rows": "Right rows in conflicts",
    "private": "Private report · counts only", "omitted": "Detail groups omitted",
    "columns": "Column audit", "rows": "Source lines", "left": "Left", "right": "Right",
    "before": "Before", "after": "After", "delta": "Difference", "net": "Net change",
    "limit": "Tolerance", "field": "Field", "text": "Text", "decision": "Decision",
    "note": "Net change = right minus left, summed over unique matched pairs only.",
    "conflict_note": "Do not pair automatically. Review every source line listed.",
    "details": "Review queue", "ignored": "Excluded columns", "keymap": "Key mapping",
    "empty": "No detail groups to show.", "lines": "Lines", "values": "Values",
    "guide": "Left is the reference. Missing means left only; added means right only.",
}
_ZH = {
    "pass": "对账通过", "fail": "需要复核", "keys": "业务键",
    "left_rows": "左表行数", "right_rows": "右表行数", "issues": "待复核键",
    "exact": "一致", "within_tolerance": "容差内", "changed": "修改",
    "missing": "缺失", "added": "新增", "conflict": "重复键冲突",
    "conflict_left_rows": "冲突涉及左表行数", "conflict_right_rows": "冲突涉及右表行数",
    "private": "隐私报告 · 仅显示汇总计数", "omitted": "未展示的明细组数",
    "columns": "按列核对", "rows": "源文件行号", "left": "左表", "right": "右表",
    "before": "原值", "after": "新值", "delta": "差额", "net": "净差额",
    "limit": "容差", "field": "列名", "text": "文本", "decision": "判定",
    "note": "净差额为右表减左表，仅汇总双方业务键均唯一且匹配的行。",
    "conflict_note": "不自动配对，请逐行核对以上来源。",
    "details": "复核队列", "ignored": "已排除列", "keymap": "业务键映射",
    "empty": "没有待展示的明细组。", "lines": "行号", "values": "字段值",
    "guide": "以左表为准。缺失指仅左表有，新增指仅右表有。",
}
_MESSAGES = {"en": _EN, "zh": _ZH}


def _literal(value: object) -> str:
    # JSON already escapes C0 controls. Hide remaining controls and bidi marks
    # without losing their exact code points, even for supplementary characters.
    raw = json.dumps(value, ensure_ascii=False)
    return "".join(
        json.dumps(ch, ensure_ascii=True)[1:-1]
        if unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} else ch
        for ch in raw
    )


def _lines(item: dict, labels: dict) -> str:
    def side(name: str) -> str:
        lines = ", ".join(map(str, item[name + "_lines"]))
        return labels[name] + ": " + (lines or "—")
    return f"{labels['lines']} · {side('left')} / {side('right')}"


def text_report(report: dict, lang: str) -> str:
    t = _MESSAGES[lang]
    s = report["summary"]
    title = t["pass" if report["ok"] else "fail"]
    out = [f"SheetStitch  ·  {title}", t["guide"]]
    for names in (("left_rows", "right_rows", "keys", "issues"),
                  ("exact", "within_tolerance", "changed", "missing", "added", "conflict"),
                  ("conflict_left_rows", "conflict_right_rows")):
        out.append("  |  ".join(f"{t[name]}: {s[name]}" for name in names))
    if report["private"]:
        return "\n".join([*out, t["private"]]) + "\n"
    out.extend(["", f"{t['keymap']}: {_literal(report['keys'])}  ·  NFC={report['nfc']}"])
    if any(report["ignored"].values()):
        out.append(f"{t['ignored']}: {_literal(report['ignored'])}")
    out.append(t["columns"] + "  /  " + t["note"])
    for col in report["columns"]:
        rule = t["text"] if col["tolerance"] is None else (
            f"{t['limit']} {col['tolerance']}  {t['net']} {col['net_delta']}"
        )
        out.append(f"  {_literal(col['left'])} → {_literal(col['right'])}  {rule}"
                   f"  {t['changed']} {col['changed']}  {t['within_tolerance']} {col['within_tolerance']}")
    for entry in report["details"]:
        out.extend(["", f"[{t[entry['status']]}] {_literal(entry['key'])}", "  " + _lines(entry, t)])
        if entry["status"] == "conflict":
            out.append("  " + t["conflict_note"])
        if "values" in entry:
            out.append("  " + _literal(entry["values"]))
        for cell in entry.get("cells", []):
            delta = f"  Δ {cell['delta']}" if "delta" in cell else ""
            out.append(f"  {_literal(cell['column'])}: {_literal(cell['before'])}"
                       f" → {_literal(cell['after'])}{delta}  ({t[cell['decision']]})")
    if report["omitted"]:
        out.extend(["", f"{t['omitted']}: {report['omitted']}"])
    return "\n".join(out) + "\n"


def csv_report(report: dict) -> str:
    """User-controlled cells are JSON strings, arrays or objects, never bare formulas."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(("record", "status", "key_json", "left_lines_json", "right_lines_json",
                     "field_json", "before_json", "after_json", "delta_json", "decision", "info_json"))
    info = {k: v for k, v in report.items() if k not in {"details", "columns"}}
    writer.writerow(["summary", "pass" if report["ok"] else "review", *([""] * 8), _literal(info)])
    for col in report.get("columns", []):
        writer.writerow(["column", *([""] * 9), _literal(col)])
    for item in report.get("details", []):
        head = ["detail", item["status"], _literal(item["key"]),
                _literal(item["left_lines"]), _literal(item["right_lines"])]
        if "cells" in item:
            for c in item["cells"]:
                writer.writerow([*head, _literal(c["column"]), _literal(c["before"]), _literal(c["after"]),
                                 _literal(c.get("delta")), c["decision"], ""])
        else:
            info = _literal(item["values"]) if "values" in item else ""
            writer.writerow([*head, "", "", "", "", "", info])
    return "\ufeff" + stream.getvalue()


def _code(value: object) -> str:
    return '<code dir="auto">' + escape(_literal(value)) + "</code>"


def _table(heads: list[str], rows: list[list[str]]) -> str:
    labels = "".join(f'<th scope="col">{h}</th>' for h in heads)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return ('<div class="scroll" tabindex="0"><table><thead><tr>' + labels
            + "</tr></thead><tbody>" + body + "</tbody></table></div>")


def _detail(item: dict, t: dict) -> str:
    status = item["status"]
    badge = f'<span class="tag {status}">{t[status]}</span>'
    out = [f'<article><header>{badge}{_code(item["key"])}</header>',
           f'<p>{_lines(item, t)}</p>']
    if status == "conflict":
        out.append(f'<strong>{t["conflict_note"]}</strong>')
    elif "cells" in item:
        rows = [[_code(c["column"]), _code(c["before"]), _code(c["after"]),
                 c.get("delta", "—"), t[c["decision"]]] for c in item["cells"]]
        out.append(_table([t[q] for q in ("field", "before", "after", "delta", "decision")], rows))
    elif item["values"]:
        out.append(_code(item["values"]))
    return "".join(out) + "</article>"


def html_report(report: dict, lang: str) -> str:
    t = _MESSAGES[lang]
    s = report["summary"]
    title = t["pass" if report["ok"] else "fail"]
    css = files("sheetstitch").joinpath("report.css").read_text(encoding="utf-8")
    out = [
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">""",
        f'<title>SheetStitch · {title}</title><style>{css}</style></head><body><main>',
        '<header class="mast"><b><i></i> SheetStitch</b><small>RECONCILIATION &nbsp; / &nbsp; 01</small></header>',
        f'<h1>{title}<span>.</span></h1><p>{t["guide"]}</p><dl class="totals">',
    ]
    for kind in ("issues", "keys", "left_rows", "right_rows"):
        out.append(f'<div><dt>{t[kind]}</dt><dd>{s[kind]}</dd></div>')
    out.append('</dl><div class="ribbon" aria-hidden="true">')
    for kind in (*PRIORITY, "exact"):
        if s[kind]:
            out.append(f'<i class="{kind}" style="flex:{s[kind]}"></i>')
    out.append('</div><dl class="kinds">')
    for kind in (*PRIORITY, "exact"):
        out.append(f'<div class="{kind}"><dt><i></i>{t[kind]}</dt><dd>{s[kind]}</dd></div>')
    out.append(f'</dl><p>{t["conflict_left_rows"]}: {s["conflict_left_rows"]} &nbsp; · &nbsp; '
               f'{t["conflict_right_rows"]}: {s["conflict_right_rows"]}</p>')
    if report["private"]:
        out.append(f'<h2>{t["private"]}</h2>')
    else:
        out.append(f'<h2>{t["columns"]}</h2><p>{t["keymap"]}: {_code(report["keys"])}'
                   f' &nbsp; NFC={report["nfc"]}</p>')
        if any(report["ignored"].values()):
            out.append(f'<p>{t["ignored"]}: {_code(report["ignored"])}</p>')
        if report["columns"]:
            rows = [[_code(c["left"]), _code(c["right"]), c["tolerance"] or t["text"],
                     str(c["changed"]), str(c["within_tolerance"]), c.get("net_delta", "—")]
                    for c in report["columns"]]
            out.append(_table([t[n] for n in ("left", "right", "limit", "changed",
                                               "within_tolerance", "net")], rows))
            out.append(f'<p>{t["note"]}</p>')
        out.append(f'<h2>{t["details"]}</h2>')
        out.extend(_detail(d, t) for d in report["details"])
        if report["omitted"]:
            out.append(f'<strong>{t["omitted"]}: {report["omitted"]}</strong>')
        elif not report["details"]:
            out.append(f'<p>{t["empty"]}</p>')
    return "\n".join(out) + '<footer>SheetStitch · v1</footer></main></body></html>\n'


def render(report: dict, fmt: str = "text", lang: str = "en") -> str:
    if fmt == "json":
        return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if fmt == "csv":
        return csv_report(report)
    return {"text": text_report, "html": html_report}[fmt](report, lang)

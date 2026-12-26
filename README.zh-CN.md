> **维护地址已变更。** [查看新版源码和文档](https://github.com/duyuuu2159/opensource-lab/blob/main/kits/sheetstitch/README.zh-CN.md) · 本仓库保留原有版本与提交记录。

# SheetStitch · 双表对账

[English](README.md) · [规则与输出契约](CONTRACT.md) · [示例原表](src/sheetstitch/samples) · [MIT 许可证](LICENSE)

仓库导出的是 TSV，订单系统导出的是 CSV。列名不同，同一个订单还有多条商品记录。SheetStitch 用指定的业务键逐组对账，告诉你**哪几组需要复核、差了多少、应回到源文件哪几行**。不上传数据，不自动修账。

![本地生成的中文对账报告](examples/report-zh.png)

## 一分钟看结果

需要 Python 3.11 或更高版本，运行时无需第三方包。可在源码根目录执行 `python -m pip install .`，也可以直接离线安装现成的 wheel：

~~~sh
python -m pip install --no-index ./dist/sheetstitch-1.0.0-py3-none-any.whl
sheetstitch --demo --private
sheetstitch --demo --format html --output 对账.html
~~~

直接打开 `对账.html`。内置演示**故意返回退出码 1**，表示报告已生成，但需要复核。

| 判定 | 样例业务键 | 核对依据 |
| --- | --- | --- |
| 重复键冲突 | A-04 / 003 | 左表第 6、7 行，右表第 5 行。列出全部来源，不任选一行，不做笛卡尔积。 |
| 缺失 | A-03 / 101 | 左表第 5 行有记录，右表没有。 |
| 新增 | A-05 / 008 | 右表第 6 行有记录，左表没有。 |
| 修改 | A-02 / 702 | 金额从 4.75 变为 5.25，状态从 paid 变为 packing。 |
| 容差内 | A-02 / 701 | 金额差 0.01，刚好等于容差；可见但不触发失败。 |
| 一致 | A-01 / 001 | 十进制金额 24.00 与 24.0 等值。 |

金额列净差额 **+0.51**，等于 0.50 加容差内的 0.01。只汇总双方唯一且成功匹配的行，缺失、新增和重复键不会被擅自折算成金额。

## 接自己的数据

~~~sh
sheetstitch 昨日库存.csv 今日库存.csv -k 仓库 -k 商品 --decimal 数量=0 --lang zh
sheetstitch 订单.csv 仓库.tsv -k order_id --map order_id=单号 --map amount=金额 --decimal amount=0.01 --lang zh
~~~

左表为基准，多个 `-k` 按顺序组成业务键。默认按文本比较，`001` 与 `1` 不同。列顺序可以不同；多列、少列、重复表头、业务键为空都会报错。未指定为十进制的字段不做隐式数值转换。

如果发布前连容差内的细微差异也要拦截，可启用严格模式：

~~~sh
sheetstitch orders.csv export.tsv -k order_id --decimal amount=0.01 --fail-on-tolerance
~~~

报告仍会把这些行标为 `within_tolerance`（容差内）。严格模式会先输出完整报告，再返回
`1`，并在标准错误中解释原因。金额完全一致时，该选项不会要求复核。

需要反复使用时，把配置保存成 UTF-8 JSON，使用 `--rules`，不要与命令行映射选项混用：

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

`map` 的目标名和 `ignore_right` 指右表列，其他配置均指左表列。未映射的列按同名匹配。容差须为非负十进制**字符串**，按绝对差判断，支持正负号及小数点，数字文本最长 128 个字符，不接受科学计数、千位分隔符、空金额和 NaN。组合字符与预组字符可用 `--nfc`（内联命令行规则）或规则 JSON 中的 `"nfc": true` 按 Unicode NFC 规范化；它不会去空格或改变大小写。使用 `--rules` 时请把该设置写入 JSON，不能再传 `--nfc`。

在源码根目录直接跑真实文件：

~~~sh
sheetstitch src/sheetstitch/samples/ledger.csv src/sheetstitch/samples/warehouse.tsv --rules src/sheetstitch/samples/rules.json --lang zh
~~~

### 同一业务键出现“缺失 + 新增”怎么办？

先用 `sheetstitch 左表.csv 右表.tsv -k id --private` 只看计数。若系统分别使用了预组字符 `é` 和分解序列 `e` + `U+0301`，两者看起来一样，但默认仍按原始文本区分。用 `sheetstitch 左表.csv 右表.tsv -k id --nfc --private` 再比较一次。

两边各有一行、且只有其他字段发生变化时，预期结果从“缺失 1、新增 1”变为“修改 1”。如果同一边规范化后有两个相同业务键，工具会报告**重复键冲突**，不会自行合并。若报“右表第 2 行：应有 2 列，实际 1 列”，先检查 TSV 是否真的用制表符分隔；文件虽叫 .tsv 但内容是逗号分隔时，可传 `--right-sep comma`。

## 报告与自动化

- `--format text` / `html`：中英文文本或可离线打开的单页报告，无脚本、无远程资源。默认简体中文，`--lang en` 切回英文。
- `--format json`：固定结构 `sheetstitch/v1`。`--format csv`：带 UTF-8 BOM 的复核表；用户数据编码为 JSON 字面量，减少公式误识别。不是可直接回写业务系统的修正表。
- `--private`：仅输出汇总计数和状态，不含业务键、原值、列名、容差、来源行号或路径。计数本身仍可能敏感。
- `--limit N`：只限制明细组数，不改变全量校验、计数、净差额与退出码。`--limit 0` 仍显示列名，不等于隐私模式。
- `-o 文件名`：请在可信的已有本地目录中指定新文件名。先在同目录完成写入，再以不覆盖方式发布。不要通过 shell 的 `>` 重定向实现防覆盖。

退出码为 **0**（一致或全部差异在容差内，包括两表仅有表头）、**1**（有效报告，需要复核）、**2**（参数、输入、配置或输出失败）。

## 适用边界

读取 CSV/TSV 导出文件，不解析原生 XLSX，也不执行公式。默认识别带或不带 BOM 的 UTF-8、带 BOM 的 UTF-16；可用 `--right-encoding gb18030` 或 `--left-sep semicolon` 单独指定一侧的编码或分隔符。双表索引与报告均在内存中，不适合无限流或无法放入内存的大表。源行号从 1 开始，跨行字段使用首行行号。

更多细节：[数据契约](CONTRACT.md) · [开发与测试](CONTRIBUTING.md)

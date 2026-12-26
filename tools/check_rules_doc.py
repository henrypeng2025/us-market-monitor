"""核对：说明书"评分规则"标签页（备份的 PDF）里的指标表，与程序 monitor/rules.py 是否逐项一致。

用法：python tools/check_rules_doc.py [docs/design/评分规则.pdf]
比较每个读数的指标个数、维度权重、每个指标的全部锚点（数值 → 分数）。条件型指标（成立 100 / 不成立 0 之类）
在说明书里是文字，只核对它们在程序里是 0/1 或 0/100 的固定结构。另外核对"仓位档位"表的五行
（适用情形、总敞口上限、融资、价值仓补仓）。不一致时逐条列出，退出码 1。
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from monitor.rules import POSITION, POSITION_TIERS, READINGS, RULES_VERSION  # noqa: E402

PAIR = re.compile(r"([+\-]?\d+(?:\.\d+)?)\s*(%|bp|亿美元)?\s*→\s*(\d+(?:\.\d+)?)")
TEXT_ONLY = {"b_div_breadth", "b_div_vix", "b_div_hy", "b_thrust50", "b_zweig", "b_repair"}   # 说明书里用文字写分数


# PDF 里个别汉字会以部首字符出现（如"⻛险"），还原后再比较
RADICALS = str.maketrans("⻛⻚⻓⻔⻢⻥⻅⻆⻋⻝⻘⻜⻬⻰⻳⻦⻨⻩⻮⻉", "风页长门马鱼见角车食青飞齐龙龟鸟麦黄齿贝")


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKC", s or "").translate(RADICALS).replace("−", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip()


def doc_rows(pdf: Path) -> list[list[str]]:
    """取出指标表的行：四格、第一格是"维度（权重%）"。"""
    import logging
    import pdfplumber
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    rows: list[list[str]] = []
    with pdfplumber.open(str(pdf)) as doc:
        for page in doc.pages:
            for table in page.extract_tables():
                for r in table:
                    # 抽取时偶尔会多出空列，去掉空格子后应正好四格
                    cells = [c for c in (norm(x) for x in r) if c]
                    if len(cells) == 4 and re.search(r"\(\d+%\)", cells[0]):
                        rows.append(cells)
    return rows


def tier_rows(pdf: Path) -> list[list[str]]:
    """取出仓位档位表的行：五格，第一格是 1–5。"""
    import logging
    import pdfplumber
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    rows = []
    with pdfplumber.open(str(pdf)) as doc:
        for page in doc.pages:
            for table in page.extract_tables():
                for r in table:
                    cells = [c for c in (norm(x) for x in r) if c]
                    if len(cells) == 5 and cells[0] in "12345" and cells[2].endswith("%"):
                        rows.append(cells)
    return rows


def cap_rows(pdf: Path) -> list[list[str]]:
    """取出仓位上限表的行：六格，第一格是市场状态，后五格是百分数。"""
    import logging
    import pdfplumber
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    rows = []
    with pdfplumber.open(str(pdf)) as doc:
        for page in doc.pages:
            for table in page.extract_tables():
                for r in table:
                    cells = [c for c in (norm(x) for x in r) if c]
                    if len(cells) == 6 and all(c.endswith("%") for c in cells[1:]):
                        rows.append(cells)
    return rows


def check_caps(pdf: Path) -> list[str]:
    want = [[st] + [f"{c}%" for c in row] for st, row in POSITION["cap_table"].items()]
    got = [[re.split(r"[（(]", squash(r[0]))[0]] + [squash(c) for c in r[1:]] for r in cap_rows(pdf)]
    return [] if got == want else [f"仓位上限表不同\n    说明书：{got}\n    程序：  {want}"]


def squash(s: str) -> str:
    return re.sub(r"\s+", "", norm(s))


def check_tiers(pdf: Path) -> list[str]:
    rows, problems = tier_rows(pdf), []
    if len(rows) != len(POSITION_TIERS):
        return [f"仓位档位表行数不同：说明书 {len(rows)} 行，程序 {len(POSITION_TIERS)} 档"]
    for cells, t in zip(rows, POSITION_TIERS):
        want = [str(t["tier"]), t["when"], f"{t['exposure_cap']}%", t["margin"], t["value_add"]]
        if [squash(c) for c in cells] != [squash(w) for w in want]:
            problems.append(f"仓位档位第 {t['tier']} 档不同\n    说明书：{cells}\n    程序：  {want}")
    return problems


def main() -> int:
    pdf = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "design" / "评分规则.pdf"
    rows = doc_rows(pdf)
    expected = []
    for key, spec in READINGS.items():
        for dkey, (dname, w, items) in spec["dims"].items():
            for iid, iname, anchors, unit, _src in items:
                expected.append((spec["name"], dname, round(w * 100), iid, iname, anchors, unit))
    problems = []
    if len(rows) != len(expected):
        problems.append(f"指标行数不同：说明书 {len(rows)} 行，程序 {len(expected)} 个指标")
    checked = 0
    for cells, (rname, dname, wpct, iid, iname, anchors, unit) in zip(rows, expected):
        dim, name, anc, _src = cells
        m = re.search(r"\((\d+)%\)", dim)
        if norm(dname).replace(" ", "") not in dim.replace(" ", "") or not m or int(m.group(1)) != wpct:
            problems.append(f"{rname}·{iid}：维度或权重不同（说明书“{dim}”，程序“{dname} {wpct}%”）")
        if iid in TEXT_ONLY:
            ok = sorted(y for _x, y in anchors) in ([0, 100],) and sorted(x for x, _y in anchors) in ([0, 1], [0, 100])
            if not ok or PAIR.search(anc):
                problems.append(f"{rname}·{iid}：应为条件型指标（说明书“{anc[:40]}”，程序 {anchors}）")
            checked += 1
            continue
        anc = anc.replace(" ", "")                       # 单元格里换行处会多出空格
        scale = 0.1 if "亿美元" in anc else 1.0          # 说明书写"3000 亿美元"，程序单位是十亿美元
        got = [(round(float(x) * scale, 6), float(y)) for x, _u, y in PAIR.findall(anc)]
        want = [(round(float(x), 6), float(y)) for x, y in anchors]
        if got != want:
            problems.append(f"{rname}·{iid} {iname}：锚点不同\n    说明书：{anc}\n    程序：  {anchors}")
        checked += 1
    problems += check_tiers(pdf) + check_caps(pdf)
    print(f"规则 {RULES_VERSION}：核对了 {checked} 个指标（说明书 {len(rows)} 行，程序 {len(expected)} 个）和仓位档位表 "
          f"{len(POSITION_TIERS)} 档、仓位上限表 {len(POSITION['cap_table'])} 行")
    if problems:
        print("不一致：")
        for p in problems:
            print("  - " + p)
        return 1
    print("全部一致：指标个数、维度权重、每个指标的锚点、仓位档位表和上限表都相同")
    return 0


if __name__ == "__main__":
    sys.exit(main())

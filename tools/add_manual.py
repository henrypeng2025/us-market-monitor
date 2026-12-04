"""录入管线抓不到、只能人工核对的月度数据。目前只有 FINRA 融资余额。

用法（在仓库根目录）：
    python tools/add_manual.py finra_margin <YYYY-MM> <借方余额，百万美元> [--no-push]

例：FINRA 页面上 Nov-26 一行 "Debit Balances in Customers' Securities Margin Accounts" 为 1,460,000：
    python tools/add_manual.py finra_margin 2026-11 1460000

数据来自 https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics
（FINRA 在次月第三周公布；网站拦截 GitHub 的访问，所以由周度报告核对后录入）。

脚本做的检查：月份必须紧接着文件里最新的月份（或者是对已有月份的更正，数值相同则不动）；
数值须在合理范围内，且与上月相差不超过 30%；不能录入还没结束的月份。通过后追加一行、提交并推送，
并打印同比。任何一项不通过就报错退出，不写文件——这时不要改脚本，在报告里注明"融资余额未更新"。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "data" / "manual" / "finra_margin.csv"
COLUMNS = ["month", "debit_musd", "available_from", "source", "entered_utc"]


def git(*args, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=check, capture_output=True, text=True)


def next_month(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    return f"{y + (mo == 12)}-{mo % 12 + 1:02d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["finra_margin"])
    ap.add_argument("month", help="YYYY-MM")
    ap.add_argument("value", help="借方余额，百万美元，可带千分位逗号")
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()

    try:
        first = dt.date.fromisoformat(a.month + "-01")
    except ValueError:
        sys.exit(f"月份写法不对：{a.month}（应为 YYYY-MM）")
    try:
        value = float(a.value.replace(",", ""))
    except ValueError:
        sys.exit(f"数值写法不对：{a.value}")
    today = dt.datetime.now(dt.timezone.utc).date()
    month_end = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    if month_end >= today:
        sys.exit(f"{a.month} 还没结束，FINRA 不可能已经公布")
    if not 100_000 < value < 10_000_000:
        sys.exit(f"数值 {value:,.0f} 不在合理范围（单位应为百万美元，目前约一百多万）")

    rows = []
    if FILE.exists():
        with open(FILE, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    by_month = {r["month"]: r for r in rows}
    if a.month in by_month:
        old = float(by_month[a.month]["debit_musd"])
        if old == value:
            print(f"{a.month} 已经录入过，数值相同（{value:,.0f}），不需要改动")
            return 0
        sys.exit(f"{a.month} 已经录入为 {old:,.0f}，与这次的 {value:,.0f} 不同。请核对 FINRA 页面；"
                 "确属 FINRA 修订时，由用户或在对话里手动更正文件")
    if rows:
        last = max(by_month)
        if a.month != next_month(last):
            sys.exit(f"文件里最新的是 {last}，下一条应该是 {next_month(last)}，不是 {a.month}")
        prev = float(by_month[last]["debit_musd"])
        if abs(value / prev - 1) > 0.30:
            sys.exit(f"与上月（{prev:,.0f}）相差 {value / prev - 1:+.0%}，超过 30%，请核对是否抄错")

    now = dt.datetime.now(dt.timezone.utc)
    rows.append({"month": a.month, "debit_musd": f"{value:.0f}", "available_from": str(today),
                 "source": "FINRA Margin Statistics 页面", "entered_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: r["month"]))

    year_ago = f"{int(a.month[:4]) - 1}{a.month[4:]}"
    if year_ago in by_month:
        yoy = (value / float(by_month[year_ago]["debit_musd"]) - 1) * 100
        print(f"已录入 {a.month} 借方余额 {value:,.0f} 百万美元；同比 {yoy:+.1f}%（上年同月 {float(by_month[year_ago]['debit_musd']):,.0f}）")
    else:
        print(f"已录入 {a.month} 借方余额 {value:,.0f} 百万美元；文件里没有上年同月，暂时算不出同比")
    print("数据管线下一次运行时采用。")

    if a.no_push:
        print("未提交（--no-push）")
        return 0
    git("add", str(FILE.relative_to(ROOT)))
    msg = f"Add FINRA margin debt for {a.month}"
    if git("commit", "-q", "-m", msg, check=False).returncode != 0:
        print("没有需要提交的变化")
        return 0
    for _ in range(3):
        if git("push", "-q", check=False).returncode == 0:
            print("已推送")
            return 0
        git("pull", "-q", "--rebase", check=False)
    sys.exit("推送失败：数据已写入本地文件但没有推送成功")


if __name__ == "__main__":
    sys.exit(main())

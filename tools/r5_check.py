"""R5 下跌确认提示：只读工具，报告用。

  python tools/r5_check.py            打印 R5 的状态和报告要用的文字
  python tools/r5_check.py --json     同样的内容，JSON 格式

规则和算法在 monitor/r5.py，v0.5 起每日管线也用它：结果在 latest.json 的 r5，brief 里有同样的一段。
本工具只读文件，不联网，不写任何东西。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from monitor import r5  # noqa: E402

text = r5.text


def compute(root: Path = ROOT) -> dict:
    return r5.compute(Path(root) / "data")


def by_day(root: Path = ROOT) -> dict[str, dict]:
    return r5.by_day(Path(root) / "data")


def main():
    ap = argparse.ArgumentParser(description="R5 下跌确认提示（只读）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = compute()
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    else:
        print(text(r))


if __name__ == "__main__":
    main()

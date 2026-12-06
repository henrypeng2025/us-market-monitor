"""打包 Norgate 版回测的 Windows 一键运行包：python tools/build_local_package.py [输出 zip 路径]

包里只有代码和说明（管线计分程序 monitor/、回测程序 backtest/、隐私检查、FINRA 人工录入数据、启动脚本），
不含任何缓存、结果或密钥。文件名全部用英文，避免 Windows 自带解压软件把中文文件名解成乱码。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "us-backtest-norgate"


def members() -> list[tuple[Path, str]]:
    out = []
    for sub in ("monitor", "backtest"):
        for f in sorted((ROOT / sub).glob("*.py")):
            out.append((f, f"{sub}/{f.name}"))
    for f in sorted((ROOT / "backtest" / "windows").iterdir()):
        out.append((f, f.name))
    out.append((ROOT / "tools" / "privacy_check.py", "tools/privacy_check.py"))
    out.append((ROOT / "data" / "manual" / "finra_margin.csv", "data/manual/finra_margin.csv"))
    for _, arc in out:
        if not arc.isascii():
            raise SystemExit(f"包里的文件名必须是英文：{arc}")
    return out


def build(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for src, arc in members():
            z.write(src, f"{TOP}/{arc}")
    return dest


if __name__ == "__main__":
    out = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / f"{TOP}.zip")
    print(out)

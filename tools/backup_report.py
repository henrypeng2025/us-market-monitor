"""把一份已交付的报告 PDF 备份到 reports/YYYY-MM/，并生成文字版、更新索引、提交推送。

用法（在仓库根目录）：
    python tools/backup_report.py "<报告 PDF 路径>" [--no-push]

PDF 文件名须是交付时的格式："YYYYMMDD 报告名称 悉尼HHMM.pdf"（YYYYMMDD 为悉尼日期），
例如 "20261205 盘前趋势预判 悉尼0100.pdf"。

做的事：
1. 检查文件确实是 PDF 且非空，按文件名里的悉尼日期放入 reports/YYYY-MM/，文件名不变。
2. 用 pdfminer 抽出文字版（同名 .txt），方便搜索和复盘对照。reportlab 内置中文字体
   生成的 PDF 不嵌入字体，pdftotext 读不出中文，pdfminer 可以。
3. 在 reports/README.md 的索引表最上方加一行（同一文件重复备份时不重复加）。
4. 提交并推送（--no-push 时只写文件）。
"""
from __future__ import annotations

import argparse
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
NAME_RE = re.compile(r"^(?P<d>\d{8}) (?P<name>.+?) 悉尼(?P<t>\d{4})\.pdf$")
INDEX_HEAD = """# 报告备份

四个定时任务每次交付报告后，把 PDF 原件和文字版存到这里，按悉尼日期分月存放。
文字版由 PDF 抽取，用于搜索和复盘对照；排版以 PDF 为准。

| 悉尼时间 | 报告 | PDF | 文字版 |
| --- | --- | --- | --- |
"""


def extract_text(pdf: Path) -> str:
    try:
        from pdfminer.high_level import extract_text as _x
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "pdfminer.six"],
                       check=True)
        from pdfminer.high_level import extract_text as _x
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    text = _x(str(pdf))
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def git(*args, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=check, capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()

    src = Path(a.pdf)
    m = NAME_RE.match(src.name)
    if not m:
        sys.exit(f"文件名不符合 'YYYYMMDD 报告名称 悉尼HHMM.pdf'：{src.name}")
    data = src.read_bytes()
    if len(data) < 500 or not data.startswith(b"%PDF"):
        sys.exit(f"不是有效的 PDF：{src}")

    d, name, t = m["d"], m["name"], m["t"]
    month_dir = REPORTS / f"{d[:4]}-{d[4:6]}"
    month_dir.mkdir(parents=True, exist_ok=True)
    dst = month_dir / src.name
    if src.resolve() != dst.resolve():
        shutil.copyfile(src, dst)

    txt = dst.with_suffix(".txt")
    try:
        body = extract_text(dst)
    except Exception as e:  # noqa: BLE001
        body = ""
        print(f"[report] 文字版抽取失败：{e!r}；只保存 PDF")
    if body.strip():
        txt.write_text(body, encoding="utf-8")
    print(f"[report] {dst.relative_to(ROOT)}（{len(data):,} 字节）；文字版 {len(body):,} 字")

    index = REPORTS / "README.md"
    text = index.read_text(encoding="utf-8") if index.exists() else INDEX_HEAD
    rel = f"{month_dir.name}/{src.name}"
    when = f"{d[:4]}-{d[4:6]}-{d[6:]} {t[:2]}:{t[2:]}"
    txt_link = f"[文字版](<{month_dir.name}/{txt.name}>)" if body.strip() else "—"
    row = f"| {when} | {name} | [PDF](<{rel}>) | {txt_link} |"
    if f"(<{rel}>)" not in text:
        head, sep, rest = text.partition("| --- | --- | --- | --- |\n")
        text = head + sep + row + "\n" + rest if sep else text.rstrip() + "\n" + row + "\n"
        index.write_text(text, encoding="utf-8")

    if a.no_push:
        return
    git("add", "reports")
    if not git("diff", "--cached", "--quiet", check=False).returncode:
        print("[report] 没有需要提交的变化")
        return
    msg = f"Back up report: {src.stem}"
    git("commit", "-q", "-m", msg)
    for _ in range(3):
        r = git("push", "-q", check=False)
        if r.returncode == 0:
            print(f"[report] 已推送：{msg}")
            return
        git("pull", "-q", "--rebase", check=False)
    sys.exit(f"[report] 推送失败：{r.stderr.strip()[:300]}")


if __name__ == "__main__":
    main()

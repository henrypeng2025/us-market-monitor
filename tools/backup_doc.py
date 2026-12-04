"""把 Claude 文档「设计说明书」的某个标签页备份到 docs/design/。

用法（在仓库根目录）：
    python tools/backup_doc.py <tab> <导出文件> [<导出文件2>] [--keep-pdf] [--note 说明] [--no-push]

    tab：main（主标签页）、rules（评分规则）、log（评分日志）
    导出文件：文档工具 export 结果被自动存成的文件（JSON，含 data.bytes_b64），可以是 pdf 或 html 导出。

做的事：
1. 解码导出文件，核对字节数与 data.bytes 一致；不一致即报错退出，什么也不写。
2. 生成文字版（方便在 GitHub 上看每次改了什么）：
   main  → 设计说明书.md（用 html 导出经 pandoc 转换；没有 html 时从 PDF 抽成 设计说明书.txt）
   rules → 评分规则.txt（pdftotext -layout，保留版面）
   log   → 评分日志.md（从 PDF 抽出三张表，转成 Markdown 表格）
3. 写入 PDF 原件：main、rules 只在文字版有变化或还没有 PDF 时写入；log 只在加 --keep-pdf 时写入
   （评分日志每天改三次，PDF 每周由周报保存一次，避免仓库膨胀）。
4. 更新 docs/design/README.md 里该标签页的"最近备份"行，提交并推送（--no-push 时只写文件）。
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "design"
TABS = {
    "main": ("设计说明书", "主标签页"),
    "rules": ("评分规则", "评分规则"),
    "log": ("评分日志", "评分日志"),
}


def _export_object(raw: str) -> dict:
    """从保存下来的工具结果里找出导出结果本身。

    见过三种样子：直接就是 {"verdict":..,"data":{..}}；包成 [{"type":"text","text":"..."}, ...]，
    其中可能先有一段提示文字、导出结果在后面的元素里；或者提示文字和导出结果连在同一段文字里。
    """
    def from_text(text: str):
        text = text.strip()
        for start in ([0] if text.startswith("{") else []) + [i for i in (text.find('{"verdict"'), text.find('{"data"')) if i > 0]:
            try:
                obj, _end = json.JSONDecoder().raw_decode(text[start:])
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and isinstance(obj.get("data"), dict) and "bytes_b64" in obj["data"]:
                return obj
        return None

    try:
        top = json.loads(raw)
    except json.JSONDecodeError:
        top = None
    if isinstance(top, dict) and isinstance(top.get("data"), dict) and "bytes_b64" in top["data"]:
        return top
    if isinstance(top, list):
        for item in top:
            text = item.get("text") if isinstance(item, dict) else item if isinstance(item, str) else None
            obj = from_text(text) if isinstance(text, str) else None
            if obj:
                return obj
    obj = from_text(raw)
    if obj:
        return obj
    sys.exit("导出文件里没有找到导出结果（应含 data.bytes_b64）。未写入任何文件。")


def load_export(path: str) -> dict:
    obj = _export_object(Path(path).read_text(encoding="utf-8"))
    data = obj["data"]
    blob = base64.b64decode(data["bytes_b64"])
    if len(blob) != int(data["bytes"]):
        sys.exit(f"字节数不符：解码 {len(blob)}，导出声明 {data['bytes']}（{path}）。未写入任何文件。")
    return {"format": data["format"], "bytes": blob, "rev": obj.get("rev"), "name": data.get("name")}


# CJK 部首补充区的字符没有兼容分解，NFKC 还原不了，按常用字手工映射
_RADICALS = str.maketrans("⻛⻚⻓⻔⻢⻥⻅⻆⻋⻝⻘⻜⻬⻰⻳⻦⻨⻩⻮⻉⻈⻊⻏⻑⻒⻕⻗⻙⻞⻟⻠⻡⻢⻣⻤⻧⻪⻫⻭⻯⻱⻲",
                          "风页长门马鱼见角车食青飞齐龙龟鸟麦黄齿贝讠⻊阝⻑⻒⻕⻗⻙⻞⻟⻠⻡马⻣⻤⻧⻪⻫⻭⻯⻱⻲")


def _nfkc(s: str) -> str:
    # PDF 里的中文常以康熙部首等兼容字符出现（如 ⽇），统一还原为常用字
    return unicodedata.normalize("NFKC", s or "").translate(_RADICALS)


def _cell(s: str | None) -> str:
    s = _nfkc(s)
    s = re.sub(r"(?<=[0-9A-Za-z])\n(?=[0-9A-Za-z])", " ", s)  # 英文和数字之间的换行改为空格
    return s.replace("\n", "").replace("|", "\\|").strip()


def pdf_to_text(pdf_bytes: bytes) -> str:
    """段落为主的标签页（主标签页无 html 时、评分规则）：pdftotext -layout，保留版面。"""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(pdf_bytes)
        f.flush()
        out = subprocess.run(["pdftotext", "-layout", f.name, "-"], check=True,
                             capture_output=True, text=True).stdout
    return _nfkc(out)


LOG_TABLES = {"市场状态": "评分日志", "倾向": "盘前判断记录", "问题": "运行备注"}


def log_pdf_to_markdown(pdf_bytes: bytes) -> str:
    """评分日志标签页：只抽 LOG_TABLES 里的几张表，按表头识别是哪张表，跨页续表接在后面。"""
    try:
        import pdfplumber  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "pdfplumber"],
                       check=True)
    import logging

    import pdfplumber
    logging.getLogger("pdfminer").setLevel(logging.ERROR)

    tables: list[dict] = []  # {"title", "header", "rows"}
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(pdf_bytes)
        f.flush()
        with pdfplumber.open(f.name) as pdf:
            for page in pdf.pages:
                for t in page.extract_tables():
                    for raw in t:
                        cells = [_cell(c) for c in raw]
                        if not any(cells):
                            continue
                        title = next((v for k, v in LOG_TABLES.items() if k in cells and "美东日期" in cells), None)
                        if title:  # 表头行
                            keep = [i for i, c in enumerate(cells) if c]
                            tables.append({"title": title, "keep": keep, "header": [cells[i] for i in keep], "rows": []})
                            continue
                        if not tables:
                            continue
                        cur = tables[-1]
                        if cells[0] and not any(cells[1:]) and len(cells[0]) > 40:
                            continue  # 混入表格的说明段落
                        row = [cells[i] if i < len(cells) else "" for i in cur["keep"]]
                        lost = [c for i, c in enumerate(cells) if c and i not in cur["keep"]]
                        if lost:  # 列对不上（跨页续表等）：多出的内容并到最后一列，不丢字
                            row[-1] = (row[-1] + " " + " ".join(lost)).strip()
                        cur["rows"].append(row)
    if not tables:
        sys.exit("评分日志 PDF 里没有识别到表格，未写入。")
    md = ["# 评分日志（备份文字版）", "", "由 PDF 抽取，排版以同目录的 PDF 或原文档为准。", ""]
    for t in tables:
        md += [f"## {t['title']}", "", "| " + " | ".join(t["header"]) + " |", "|" + " --- |" * len(t["header"])]
        md += ["| " + " | ".join(r) + " |" for r in t["rows"]]
        md.append("")
    return "\n".join(md)


def html_to_markdown(html_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".html") as f:
        f.write(html_bytes)
        f.flush()
        out = subprocess.run(["pandoc", "-f", "html", "-t", "gfm", "--wrap=none", f.name],
                             check=True, capture_output=True, text=True).stdout
    return re.sub(r'<span atom="mention"[^>]*>@[^<]*</span>', "Henry", out)


def update_readme(label: str, stamp: str):
    path = OUT / "README.md"
    text = path.read_text(encoding="utf-8")
    line = f"| {label} | {stamp} |"
    pat = re.compile(rf"^\| {re.escape(label)} \| .* \|$", re.M)
    if pat.search(text):
        text = pat.sub(line, text)
    else:
        text = text.rstrip() + "\n" + line + "\n"
    path.write_text(text, encoding="utf-8")


def git(*args, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=check, capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tab", choices=TABS)
    ap.add_argument("exports", nargs="+")
    ap.add_argument("--keep-pdf", action="store_true")
    ap.add_argument("--note", default="")
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()

    base, label = TABS[a.tab]
    ex = [load_export(p) for p in a.exports]
    pdf = next((e for e in ex if e["format"] == "pdf"), None)
    html = next((e for e in ex if e["format"] == "html"), None)
    rev = next((e["rev"] for e in ex if e["rev"] is not None), None)
    OUT.mkdir(parents=True, exist_ok=True)

    if a.tab == "main" and html is not None:
        md_path, md = OUT / f"{base}.md", html_to_markdown(html["bytes"])
    elif pdf is None:
        sys.exit("需要 pdf 导出（main 也可用 html 导出）。")
    elif a.tab == "log":
        md_path, md = OUT / f"{base}.md", log_pdf_to_markdown(pdf["bytes"])
    else:
        md_path, md = OUT / f"{base}.txt", pdf_to_text(pdf["bytes"])
    old = md_path.read_text(encoding="utf-8") if md_path.exists() else None
    md_path.write_text(md, encoding="utf-8")
    changed = old != md

    pdf_path = OUT / f"{base}.pdf"
    wrote_pdf = False
    if pdf is not None and (a.keep_pdf or (a.tab != "log" and (changed or not pdf_path.exists()))):
        pdf_path.write_bytes(pdf["bytes"])
        wrote_pdf = True

    now = dt.datetime.now(ZoneInfo("America/New_York"))
    syd = now.astimezone(ZoneInfo("Australia/Sydney"))
    stamp = (f"美东 {now:%Y-%m-%d %H:%M} / 悉尼 {syd:%Y-%m-%d %H:%M}，rev {rev}"
             f"{'，含 PDF' if wrote_pdf else ''}{'，' + a.note if a.note else ''}")
    if changed or wrote_pdf:
        update_readme(label, stamp)
    print(f"[backup] {label}: 文字版{'有变化' if changed else '无变化'}；PDF {'已写入' if wrote_pdf else '未写入'}；rev {rev}")

    if a.no_push:
        return
    git("add", "docs/design")
    if not git("diff", "--cached", "--quiet", check=False).returncode:
        print("[backup] 没有需要提交的变化")
        return
    msg = f"Back up {label} (rev {rev}){' — ' + a.note if a.note else ''}"
    git("commit", "-q", "-m", msg)
    for attempt in range(3):
        r = git("push", "-q", check=False)
        if r.returncode == 0:
            print(f"[backup] 已推送：{msg}")
            return
        git("pull", "-q", "--rebase", check=False)
    sys.exit(f"[backup] 推送失败：{r.stderr.strip()[:300]}")


if __name__ == "__main__":
    main()

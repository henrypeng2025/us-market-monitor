"""tools/pdf_fonts.py 的自测：嵌入字体后 GPT 等能读出文字；不嵌入的旧写法要被检查拦下。

运行：python -m pytest -q tests/test_pdf_fonts.py，或 python tests/test_pdf_fonts.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pdf_fonts  # noqa: E402

TITLE = "2026年12月10日 美股睡前趋势预判 悉尼03:45"


def _sample(path: str, font: str | None, text_fn=lambda s: s) -> None:
    """一份像报告的样本：标题、正文、表格（含没放 Paragraph 的普通文字）、图表、直接画的字。"""
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["Normal"], fontName=font) if font else ss["Normal"]
    head = ParagraphStyle("h", parent=ss["Heading2"], fontName=font) if font else ss["Heading2"]
    d = Drawing(400, 160)
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 40, 30, 320, 110
    lp.data = [[(1, 60), (2, 62), (3, 58)], [(1, 30), (2, 35), (3, 41)]]
    d.add(lp)
    d.add(String(40, 145, text_fn("评分轨迹：短期趋势与系统性风险")))   # 没写 fontName，靠默认
    t = Table([[Paragraph(text_fn("读数"), body), Paragraph(text_fn("数值"), body)],
               [text_fn("短期趋势"), "62"],              # 普通文字，没放 Paragraph
               [text_fn("系统性风险"), text_fn("L2（较昨日 −1）")]])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story = [Paragraph(text_fn(TITLE), head),
             Paragraph(text_fn("<b>决策卡</b>：市场状态 牛市；风险等级 L2；仓位上限 110%。标普 500 −0.40%（0.4σ），"
                               "VIX ≥ 20 未成立 ✓；R5 下跌确认 未成立 ✗ ⚠️ 🔴"), body),
             t, d, PageBreak(), Paragraph(text_fn("第二页：睡着后的时间表与风险清单。"), body)]

    def on_page(canvas, doc):
        canvas.drawString(40, 20, text_fn("美股监控系统 第 %d 页" % doc.page))   # 直接画，用画布默认字体

    SimpleDocTemplate(path, pagesize=A4).build(story, onFirstPage=on_page, onLaterPages=on_page)


def _tmp(name: str) -> str:
    return os.path.join(tempfile.mkdtemp(prefix="pdffont_"), name)


def _run_isolated(code: str) -> subprocess.CompletedProcess:
    """reportlab 的默认字体会被改，旧写法要在干净的新进程里生成。"""
    tools = str(Path(__file__).resolve().parents[1] / "tools")
    tests = str(Path(__file__).resolve().parent)
    return subprocess.run([sys.executable, "-c", f"import sys; sys.path[:0]=[{tools!r},{tests!r}]\n" + code],
                          capture_output=True, text=True)


def test_safe_replaces_missing_symbols():
    assert pdf_fonts.safe("−0.4% – ✓ ✗ ⚠️ 🔴🟢") == "-0.4% - √ × ！ ●●"
    assert pdf_fonts.safe("美股 L2 ≥ σ") == "美股 L2 ≥ σ"
    assert pdf_fonts.safe("") == ""


def test_embedded_font_passes_check_and_text_is_readable():
    pdf = _tmp("new.pdf")
    r = _run_isolated(f"import pdf_fonts, test_pdf_fonts as T\nF=pdf_fonts.register_cjk()\n"
                      f"T._sample({pdf!r}, F, pdf_fonts.safe)")
    assert r.returncode == 0, r.stderr
    ok, notes = pdf_fonts.check(pdf)
    assert ok, notes
    text = pdf_fonts._text(pdf)
    for s in ("美股睡前趋势预判", "决策卡", "短期趋势", "系统性风险", "评分轨迹", "第二页", "美股监控系统"):
        assert s in text, (s, text[:300])


def test_cid_font_is_rejected():
    """旧写法：STSong-Light 不嵌入字体，检查必须不通过。"""
    pdf = _tmp("old.pdf")
    r = _run_isolated("from reportlab.pdfbase import pdfmetrics\n"
                      "from reportlab.pdfbase.cidfonts import UnicodeCIDFont\n"
                      "pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))\n"
                      f"import test_pdf_fonts as T\nT._sample({pdf!r}, 'STSong-Light')")
    assert r.returncode == 0, r.stderr
    ok, notes = pdf_fonts.check(pdf)
    assert not ok
    assert any("没有嵌入" in n for n in notes) or any("抽不出" in n or "几乎" in n for n in notes), notes


def test_symbols_are_substituted_automatically():
    """没手动调用 safe()：− ✓ ✗ ⚠ 🔴 也会自动换成字体里有的，不会留下空白。"""
    pdf = _tmp("auto.pdf")
    r = _run_isolated(f"import pdf_fonts, test_pdf_fonts as T\nF=pdf_fonts.register_cjk()\nT._sample({pdf!r}, F)")
    assert r.returncode == 0, r.stderr
    ok, notes = pdf_fonts.check(pdf)
    assert ok, notes
    assert "-0.40%" in pdf_fonts._text(pdf)


def test_missing_glyphs_are_reported():
    """字体里没有、safe() 也没覆盖的字符（如 🚀），检查要拦下来。"""
    pdf = _tmp("hole.pdf")
    r = _run_isolated(f"import pdf_fonts, test_pdf_fonts as T\nF=pdf_fonts.register_cjk()\n"
                      f"T._sample({pdf!r}, F, lambda s: s.replace('决策卡', '决策卡🚀'))")
    assert r.returncode == 0, r.stderr
    ok, notes = pdf_fonts.check(pdf)
    assert not ok and any("字体里没有" in n for n in notes), notes


def test_noto_conversion_fallback():
    """没有文泉驿等 TrueType 中文字体时，转换 Noto 也能用（机器上没有 Noto 就跳过）。"""
    import glob
    if not glob.glob("/usr/share/fonts/**/NotoSansCJK-Regular.ttc", recursive=True):
        return
    pdf = _tmp("noto.pdf")
    ttf = _tmp("fallback.ttf")
    r = _run_isolated("import pdf_fonts, test_pdf_fonts as T\n"
                      "pdf_fonts.CANDIDATES=[]\npdf_fonts._fc_list_candidates=lambda: []\n"
                      f"pdf_fonts.FALLBACK_TTF={ttf!r}\nF=pdf_fonts.register_cjk()\n"
                      f"T._sample({pdf!r}, F, pdf_fonts.safe)")
    assert r.returncode == 0, r.stderr
    assert os.path.exists(ttf)
    ok, notes = pdf_fonts.check(pdf)
    assert ok, notes
    pdf_fonts.register_cjk()   # 恢复：状态文件指回正常字体


def test_cli():
    pdf = _tmp("cli.pdf")
    _run_isolated(f"import pdf_fonts, test_pdf_fonts as T\nF=pdf_fonts.register_cjk()\nT._sample({pdf!r}, F, pdf_fonts.safe)")
    tool = Path(__file__).resolve().parents[1] / "tools" / "pdf_fonts.py"
    r = subprocess.run([sys.executable, str(tool), "check", pdf], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("字体检查：通过"), r.stdout + r.stderr


if __name__ == "__main__":
    if not shutil.which("pdffonts"):
        print("提示：没有 pdffonts，嵌入检查会跳过")
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("通过", name)
    print("全部通过")

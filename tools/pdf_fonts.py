"""报告 PDF 的中文字体：把字体嵌进 PDF，让 GPT 等其他 AI 和各种 PDF 软件都能读出文字。

为什么：reportlab 内置的 CID 字体（STSong-Light 等）不嵌入 PDF，文件里只写字体名字。
读 PDF 的软件自己没有这套中文字体包时，文字抽不出来、页面显示成空白（2026-12-10 用 poppler 实测）。
用户 2026-12-10 要求：美股和 A 股的所有报告都要用 GPT 能读出来的字体。
这里改用 TrueType 字体嵌入（只嵌入用到的字），一份报告大约多几百 KB。
美股仓库（us-market-monitor）和 A 股仓库（a-share-monitor）各有一份，内容相同；改一处要两处一起改。

生成报告的脚本里：
    import sys; sys.path.insert(0, "<仓库目录>/tools")
    from pdf_fonts import register_cjk, safe
    FONT = register_cjk()   # 注册并返回字体名 "CJK"；同时把 reportlab 的默认字体都换成它
    ... 所有 ParagraphStyle、表格、图表标签都用 fontName=FONT ...
    字体里没有的几个常用符号（− – ✓ ✗ ⚠ 和彩色圆点等）会自动换成字体里有的（见 SUBST），不用自己处理。

生成后检查（命令行，只读）：
    python tools/pdf_fonts.py check "<报告.pdf>"
第一行是"字体检查：通过"才交付；"字体检查：不通过"时按它写的原因改好再生成、再检查。
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

NAME = "CJK"
FALLBACK_TTF = os.path.join(tempfile.gettempdir(), "report_cjk_fallback.ttf")
FONT_PATH = ""   # register_cjk() 选中的字体文件
PROBE = "美股A股报告趋势判定风险等级仓位档位顶部底部"

# 按顺序试：都是 TrueType 轮廓（reportlab 只支持这种）。Noto CJK 是 PostScript 轮廓，不能直接用。
CANDIDATES = [
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/wqy-microhei/wqy-microhei.ttc", 0),
]

# 字体里常缺的符号 → 换成文泉驿正黑里有的
SUBST = {
    "−": "-",   # − 数学减号
    "–": "-",   # – 短横线
    "✓": "√", "✔": "√",   # ✓ ✔
    "✗": "×", "✘": "×",   # ✗ ✘
    "⚠": "！",  # ⚠
    "️": "",    # 表情变体符
    "\U0001F534": "●", "\U0001F7E2": "●", "\U0001F7E1": "●", "\U0001F7E0": "●",  # 彩色圆点
    "⬆": "↑", "⬇": "↓",
}

STANDARD14 = {
    "Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique",
    "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique",
    "Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic", "Symbol", "ZapfDingbats",
}


def safe(text: str) -> str:
    """把字体里常缺的符号换成字体里有的。其余字符不动。"""
    if not text:
        return text
    return "".join(SUBST.get(c, c) for c in str(text))


def _load(path: str, index: int):
    from reportlab.pdfbase.ttfonts import TTFont
    font = TTFont(NAME, path, subfontIndex=index) if path.lower().endswith(".ttc") else TTFont(NAME, path)
    cmap = font.face.charToGlyph
    if any(ord(c) not in cmap for c in PROBE):
        raise ValueError("缺常用汉字")
    return font


def _fc_list_candidates() -> list[tuple[str, int]]:
    out = []
    if shutil.which("fc-list"):
        r = subprocess.run(["fc-list", ":lang=zh", "file", "index", "fontformat"],
                           capture_output=True, text=True)
        for line in r.stdout.splitlines():
            m = re.match(r"(.+?):\s*:?(?:index=(\d+))?.*fontformat=TrueType", line)
            if m and m.group(1).lower().endswith((".ttf", ".ttc")):
                item = (m.group(1).strip(), int(m.group(2) or 0))
                if item not in out:
                    out.append(item)
    out += [(p, 0) for p in glob.glob("/usr/share/fonts/**/DroidSansFallback*.ttf", recursive=True)]
    return out


def _convert_noto() -> str | None:
    """最后一招：把 Noto Sans CJK SC（PostScript 轮廓）的常用字转成 TrueType，约 10 秒。"""
    if os.path.exists(FALLBACK_TTF):
        return FALLBACK_TTF
    files = sorted(glob.glob("/usr/share/fonts/**/NotoSansCJK-Regular.ttc", recursive=True)
                   + glob.glob("/usr/share/fonts/**/NotoSansCJK*Regular*.otf", recursive=True))
    if not files:
        return None
    try:
        from fontTools import subset
        from fontTools.pens.cu2quPen import Cu2QuPen
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTCollection, TTFont as FT, newTable
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "fonttools"],
                       check=False)
        from fontTools import subset
        from fontTools.pens.cu2quPen import Cu2QuPen
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTCollection, TTFont as FT, newTable
    src = files[0]
    if src.lower().endswith(".ttc"):
        fonts = TTCollection(src).fonts
        f = next((x for x in fonts if x["name"].getDebugName(1) == "Noto Sans CJK SC"), fonts[0])
    else:
        f = FT(src)
    uni = set(range(0x20, 0x250)) | set(range(0x370, 0x400)) | set(range(0x2000, 0x2BFF)) \
        | set(range(0x3000, 0x3100)) | set(range(0x4E00, 0xA000)) | set(range(0xFF00, 0xFFF0))
    opts = subset.Options()
    opts.layout_features = []
    opts.notdef_outline = True
    opts.name_IDs = ["*"]
    opts.hinting = False
    s = subset.Subsetter(opts)
    s.populate(unicodes=uni)
    s.subset(f)
    gs = f.getGlyphSet()
    glyf = newTable("glyf")
    glyf.glyphOrder = f.getGlyphOrder()
    glyf.glyphs = {}
    for g in f.getGlyphOrder():
        pen = TTGlyphPen(gs)
        gs[g].draw(Cu2QuPen(pen, 1.0, reverse_direction=True))
        glyf[g] = pen.glyph()
    f["glyf"] = glyf
    f["loca"] = newTable("loca")
    maxp = f["maxp"]
    maxp.tableVersion = 0x00010000
    for k in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs",
              "maxStackElements", "maxSizeOfInstructions", "maxComponentElements"):
        setattr(maxp, k, 0)
    maxp.maxZones = 1
    f["head"].glyphDataFormat = 0
    for t in ("CFF ", "VORG"):
        if t in f:
            del f[t]
    f["post"].formatType = 3.0
    f.sfntVersion = "\x00\x01\x00\x00"
    f.save(FALLBACK_TTF)
    return FALLBACK_TTF


def _set_defaults(name: str) -> None:
    """把 reportlab 各处的默认字体换成中文字体，漏写 fontName 的地方也不会变成读不出的字。"""
    from reportlab import rl_config
    import reportlab.lib.styles as styles
    import reportlab.platypus.tables as tables
    import reportlab.graphics.shapes as shapes
    rl_config.canvas_basefontname = name
    for attr in ("_baseFontName", "_baseFontNameB", "_baseFontNameI", "_baseFontNameBI"):
        setattr(styles, attr, name)
    styles.ParagraphStyle.defaults["fontName"] = name
    styles.ParagraphStyle.defaults["bulletFontName"] = name
    tables.CellStyle.fontname = name
    shapes.STATE_DEFAULTS["fontName"] = name


def _auto_safe(font) -> None:
    """用这个字体写的每一段文字（段落、表格、图表、画布）都先过 safe()，排版宽度也按换过的字算。"""
    split, width = font.splitString, font.stringWidth

    def splitString(text, doc, encoding="utf-8"):
        if isinstance(text, bytes):
            text = text.decode(encoding)
        return split(safe(text), doc, encoding)

    def stringWidth(text, size, encoding="utf-8"):
        if isinstance(text, bytes):
            text = text.decode(encoding)
        return width(safe(text), size, encoding)

    font.splitString = splitString
    font.stringWidth = stringWidth


def register_cjk(set_defaults: bool = True) -> str:
    """注册一个会嵌入 PDF 的中文字体，返回字体名（"CJK"）。找不到能用的字体时报错。"""
    from reportlab.pdfbase import pdfmetrics
    tried = []
    font = None
    path = index = None
    for p, i in CANDIDATES + _fc_list_candidates():
        if not os.path.exists(p) or (p, i) in tried:
            continue
        tried.append((p, i))
        try:
            font = _load(p, i)
            path, index = p, i
            break
        except Exception:  # noqa: BLE001  不支持的格式或缺字，换下一个
            continue
    if font is None:
        t = time.time()
        conv = _convert_noto()
        if conv:
            font = _load(conv, 0)
            path, index = conv, 0
            print(f"pdf_fonts：没有现成的 TrueType 中文字体，已把 Noto Sans CJK 转成 TrueType（{time.time() - t:.0f} 秒）")
    if font is None:
        raise RuntimeError("找不到能嵌入 PDF 的中文字体（试过：" + "、".join(p for p, _ in tried) + "，Noto 转换也不可用）")
    _auto_safe(font)
    pdfmetrics.registerFont(font)
    pdfmetrics.registerFontFamily(NAME, normal=NAME, bold=NAME, italic=NAME, boldItalic=NAME)
    if set_defaults:
        _set_defaults(NAME)
    global FONT_PATH
    FONT_PATH = f"{path}（{index}）" if str(path).lower().endswith(".ttc") else str(path)
    return NAME


# ---------------- 检查 ----------------

def _pdffonts(pdf: str) -> list[dict] | None:
    if not shutil.which("pdffonts"):
        return None
    r = subprocess.run(["pdffonts", pdf], capture_output=True, text=True)
    rows = []
    for line in r.stdout.splitlines()[2:]:
        parts = line.split()
        if len(parts) < 7:
            continue
        # 末尾固定为 emb sub uni object ID
        emb, uni = parts[-5], parts[-3]
        rows.append({"name": parts[0], "emb": emb, "uni": uni})
    return rows


def _text(pdf: str, pages: int = 3) -> str | None:
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-l", str(pages), "-enc", "UTF-8", pdf, "-"],
                           capture_output=True, text=True)
        return r.stdout
    try:
        import pypdf
        rd = pypdf.PdfReader(pdf)
        return "".join((p.extract_text() or "") for p in rd.pages[:pages])
    except Exception:  # noqa: BLE001
        return None


def _missing_glyphs(pdf: str) -> list[str] | None:
    """reportlab 把字体里没有的字画成 0 号字形，抽出来是 \\x00。返回每处前后的文字。"""
    try:
        import pypdf
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "pypdf"],
                       capture_output=True, check=False)
        try:
            import pypdf
        except ImportError:
            return None
    import logging
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    holes = []
    for page in pypdf.PdfReader(pdf).pages:
        t = page.extract_text() or ""
        for m in re.finditer("\x00", t):
            holes.append(t[max(0, m.start() - 8):m.start()].replace("\n", " ") + "■"
                         + t[m.end():m.end() + 8].replace("\n", " "))
    return holes


def check(pdf: str) -> tuple[bool, list[str]]:
    """返回（是否通过，说明行）。只读，不改文件。"""
    notes: list[str] = []
    ok = True
    if not os.path.exists(pdf) or os.path.getsize(pdf) == 0:
        return False, [f"文件不存在或是空的：{pdf}"]
    rows = _pdffonts(pdf)
    if rows is None:
        notes.append("没有 pdffonts，跳过字体嵌入检查")
    else:
        bad = [r["name"] for r in rows
               if r["name"].split("+")[-1] not in STANDARD14 and (r["emb"] != "yes" or r["uni"] != "yes")]
        if bad:
            ok = False
            notes.append("有字体没有嵌入或没有文字映射（GPT 等读不出）：" + "、".join(bad)
                         + "。不要用 STSong-Light 等内置 CID 字体，改用 register_cjk() 注册的字体")
        emb = sorted({r["name"].split("+")[-1] for r in rows if r["emb"] == "yes"})
        notes.append("嵌入的字体：" + ("、".join(emb) if emb else "无"))
    text = _text(pdf)
    if text is None:
        ok = False
        notes.append("抽不出文字（没有 pdftotext，也没有 pypdf）")
    else:
        n = len(re.findall(r"[一-鿿]", text))
        notes.append(f"前 3 页抽出 {n} 个汉字")
        if n < 10:
            ok = False
            notes.append("前 3 页几乎抽不出汉字：中文没有用 register_cjk() 的字体，或者写成了图片")
        holes = _missing_glyphs(pdf)
        if holes is None:
            notes.append("没有 pypdf，跳过缺字检查")
        elif holes:
            ok = False
            notes.append(f"有 {len(holes)} 处字符字体里没有，PDF 里显示成空白或方框，例如：" + " / ".join(holes[:5])
                         + "。把这些符号换个写法（例如换成中文或普通符号）再生成")
    return ok, notes


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] != "check":
        print(__doc__)
        return 2
    all_ok = True
    for pdf in argv[1:]:
        ok, notes = check(pdf)
        all_ok &= ok
        print(("字体检查：通过" if ok else "字体检查：不通过") + f"（{os.path.basename(pdf)}）")
        for n in notes:
            print("  " + n)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

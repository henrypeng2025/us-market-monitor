import io, re, requests
from pdfminer.high_level import extract_text
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
U = "https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_{}.pdf"
out = []
for d in ["050126", "061826", "071026", "073126", "100226", "101626", "103026", "110626"]:
    r = requests.get(U.format(d), headers=UA, timeout=60)
    out.append(f"===== {d} {r.status_code} {len(r.content)}")
    if r.status_code != 200:
        continue
    t = re.sub(r"\s+", " ", extract_text(io.BytesIO(r.content), maxpages=16))
    for kw in ("forward 12-month P/E ratio", "forward 12-month EPS estimate", "average price", "two days before"):
        for m in list(re.finditer(re.escape(kw), t))[:2]:
            s = max(0, m.start() - 220)
            out.append(f"[{kw}] {t[s:m.end()+160]}")
open("probe/sample.txt", "w", encoding="utf-8").write("\n".join(out))

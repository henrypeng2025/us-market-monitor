import io, re, requests
from pdfminer.high_level import extract_text
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
U = "https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_{}.pdf"
out = []
for d in ["050126", "072426", "061826", "100926"]:
    r = requests.get(U.format(d), headers=UA, timeout=60)
    out.append(f"===== {d} {r.status_code} {len(r.content)}")
    t = re.sub(r"\s+", " ", extract_text(io.BytesIO(r.content)))
    out.append(f"chars {len(t)}; head: {t[:200]}")
    for kw in ("price of the index", "EPS estimate has", "P/E ratio for the S&P 500 is"):
        for m in list(re.finditer(re.escape(kw), t))[:3]:
            s = max(0, m.start() - 200)
            out.append(f"[{kw}] {t[s:m.end()+200]}")
open("probe/sample.txt", "w", encoding="utf-8").write("\n".join(out))

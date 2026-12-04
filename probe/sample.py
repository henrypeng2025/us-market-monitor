import io, re, requests, pandas as pd
from pdfminer.high_level import extract_text
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
out = []
def p(*a): out.append(" ".join(str(x) for x in a))
# AAII latest data rows
b = requests.get("https://www.aaii.com/files/surveys/sentiment.xls", headers=UA, timeout=60).content
df = pd.read_excel(io.BytesIO(b), sheet_name="SENTIMENT", header=None)
d = df[pd.to_datetime(df[0], errors="coerce").notna()]
p("AAII last rows:"); p(d.tail(5).iloc[:, :8].to_string())
# Shiller new site links
h = requests.get("https://shillerdata.com/", headers=UA, timeout=60).text
links = sorted(set(re.findall(r'(https?://[^"\'\s>]+)', h)))
p("Shiller links:"); [p(l) for l in links if any(k in l.lower() for k in ("xls", "ie_data", "download", "blob", "drive", "wsimg"))]
# FactSet sentences
b = requests.get("https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_112026.pdf", headers=UA, timeout=60).content
open("/tmp/fs.pdf", "wb").write(b)
t = re.sub(r"\s+", " ", extract_text("/tmp/fs.pdf", maxpages=14))
for kw in ("price increase", "price decrease", "price reaction", "two days before", "forward 12-month EPS", "four weeks", "past week", "forward 12-month P/E", "bottom-up EPS", "Market Rewarding", "Market Punishing"):
    for m in re.finditer(re.escape(kw), t):
        s = max(0, m.start() - 250); p(f"[{kw}] ...{t[s:m.end()+250]}...")
open("probe/sample.txt", "w", encoding="utf-8").write("\n".join(out))

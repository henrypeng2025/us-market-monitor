"""一次性探测：AAII 网页上的情绪调查表结构（只打印，不写任何文件）。"""
import io, re
import pandas as pd, requests
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
url = "https://www.aaii.com/sentimentsurvey/sent_results"
r = requests.get(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9"}, timeout=60)
print("HTTP", r.status_code, len(r.text))
tables = pd.read_html(io.StringIO(r.text))
print("tables", len(tables))
for i, t in enumerate(tables):
    print("--- table", i, t.shape, list(t.columns)[:6])
    print(t.head(8).to_string())
    print(t.tail(3).to_string())
i = r.text.find("Bullish")
print("SNIPPET", re.sub(r"\s+", " ", r.text[max(0, i - 300): i + 900]))

"""一次性探测：打印 AAII 结果页里表格的原始 HTML（只打印，不写任何文件）。"""
import re
import requests
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
for url in ["https://www.aaii.com/sentimentsurvey/sent_results"]:
    r = requests.get(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9"}, timeout=60)
    t = r.text
    print("HTTP", r.status_code, len(t), "tables:", t.count("<table"))
    for m in re.finditer(r"<table", t):
        end = t.find("</table>", m.start())
        seg = t[m.start(): end + 8]
        print("=== TABLE at", m.start(), "len", len(seg))
        print(re.sub(r"\s+", " ", seg)[:2500])
        print("... TAIL:", re.sub(r"\s+", " ", seg)[-600:])

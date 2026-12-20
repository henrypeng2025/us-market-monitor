"""一次性探测：AAII 情绪数据现在从哪能取到最新一期（只打印，不写任何文件）。"""
import io, re, time
import pandas as pd, requests
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
XLS = "https://www.aaii.com/files/surveys/sentiment.xls"
variants = {
  "ua_only": {"User-Agent": UA},
  "full": {"User-Agent": UA, "Accept": "application/vnd.ms-excel,application/octet-stream,*/*;q=0.8",
           "Referer": "https://www.aaii.com/sentimentsurvey", "Accept-Language": "en-US,en;q=0.9"},
}
def show_xls(name, url, h):
    try:
        r = requests.get(url, headers=h, timeout=60)
        head = r.content[:8]
        info = f"{name}: HTTP {r.status_code} {r.headers.get('Content-Type')} {len(r.content)}B head={head!r} " \
               f"cache={r.headers.get('Cache-Control')} age={r.headers.get('Age')} lastmod={r.headers.get('Last-Modified')} cf={r.headers.get('CF-Cache-Status')} server={r.headers.get('Server')}"
        if head.startswith(b"\xd0\xcf\x11\xe0") or head.startswith(b"PK"):
            raw = pd.read_excel(io.BytesIO(r.content), sheet_name="SENTIMENT", header=None,
                                engine="xlrd" if head.startswith(b"\xd0") else "openpyxl")
            d = pd.to_datetime(raw[0], errors="coerce").dropna()
            info += f" last={d.max().date()} rows={len(d)}"
        else:
            info += " text=" + re.sub(r"\s+", " ", r.content[:200].decode("utf-8", "replace"))
        print(info, flush=True)
    except Exception as e:
        print(name, "ERROR", repr(e), flush=True)
for n, h in variants.items():
    show_xls(n, XLS, h)
show_xls("bust", f"{XLS}?t={int(time.time())}", variants["full"])
for url in ["https://www.aaii.com/sentimentsurvey/sent_results", "https://www.aaii.com/sentimentsurvey"]:
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Language": "en-US,en;q=0.9"}, timeout=60)
        txt = r.text
        dates = re.findall(r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}(?:, \d{4})?", txt)
        pcts = re.findall(r"\d{1,2}\.\d%", txt)
        links = sorted(set(re.findall(r"https?://[^\"' ]+\.xlsx?|/files/[^\"' ]+", txt)))[:10]
        print(url, "HTTP", r.status_code, len(txt), "dates", dates[:6], "pcts", pcts[:9], "links", links, flush=True)
    except Exception as e:
        print(url, "ERROR", repr(e), flush=True)

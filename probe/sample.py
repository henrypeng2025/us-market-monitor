import io, re, requests, pandas as pd
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
out = []
def p(*a): out.append(" ".join(str(x) for x in a))
h = requests.get("https://shillerdata.com/", headers=UA, timeout=60).text
p("blobby/xls refs:", sorted(set(re.findall(r'[^"\'\s]*(?:blobby|downloads|\.xls)[^"\'\s]*', h)))[:30])
for u in ["https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/downloads/ie_data.xls",
          "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/downloads/ie_data.xls?ver=1",
          "https://shillerdata.com/ie_data.xls"]:
    try:
        r = requests.get(u, headers=UA, timeout=60)
        p(u, r.status_code, r.headers.get("content-type"), len(r.content))
        if r.status_code == 200 and r.content[:4] == b"\xd0\xcf\x11\xe0":
            df = pd.read_excel(io.BytesIO(r.content), sheet_name="Data", header=None)
            p(df.dropna(how="all").iloc[-4:, [0, 1, 12]].to_string())
    except Exception as e:
        p(u, "ERR", repr(e)[:200])
open("probe/sample.txt", "w", encoding="utf-8").write("\n".join(out))

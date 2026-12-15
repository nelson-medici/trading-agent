import sys, os, io, zipfile, urllib.request, re, concurrent.futures as cf
B="https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
OUT=sys.argv[1]
coins="BTC ETH BNB XRP ADA LTC BCH EOS TRX XLM LINK ETC NEO ATOM XTZ DOGE VET ONT IOTA ZEC DASH QTUM ALGO MATIC".split()
def ls(prefix):
    keys=[];marker=""
    while True:
        u=f"{B}?prefix={prefix}&marker={marker}"
        x=urllib.request.urlopen(u,timeout=60).read().decode()
        k=re.findall(r"<Key>([^<]+\.zip)</Key>",x); keys+=k
        if "<IsTruncated>true" in x and k: marker=k[-1]
        else: return keys
def get(key):
    d=urllib.request.urlopen(f"{B}/{key}",timeout=60).read()
    z=zipfile.ZipFile(io.BytesIO(d)); return z.read(z.namelist()[0]).decode()
jobs=[]
for c in coins:
    s=c+"USDT"
    for kind,pref in [("spot",f"data/spot/monthly/klines/{s}/1d/"),("spotd",f"data/spot/daily/klines/{s}/1d/{s}-1d-2026-12"),
                      ("perp",f"data/futures/um/monthly/klines/{s}/1d/"),("perpd",f"data/futures/um/daily/klines/{s}/1d/{s}-1d-2026-12"),
                      ("fund",f"data/futures/um/monthly/fundingRate/{s}/")]:
        jobs.append((c,kind,pref))
def run(j):
    c,kind,pref=j
    try: keys=[k for k in ls(pref) if re.search(r"-(2019-(0[89]|1[0-2])|202[0-6]-\d\d)(-\d\d)?\.zip$",k)]
    except Exception as e: return c,kind,"ERR "+str(e)
    with open(f"{OUT}/{c}_{kind}.csv","w") as f:
        for k in sorted(keys):
            try: f.write(get(k).rstrip("\n")+"\n")
            except Exception as e: pass
    return c,kind,len(keys)
with cf.ThreadPoolExecutor(16) as ex:
    for r in ex.map(run,jobs): print(*r)

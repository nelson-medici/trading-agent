"""Seguimiento prospectivo de E39-B y S5b desde el lunes 2026-12-28, con la regla congelada (engine/docs/resultados-e39-*.md).
Uso: python prospectivo.py DATOS SALIDA.csv [FIN AAAA-MM-DD]. Baja velas 1d de BTC y ETH (S3 de Binance) y simula con el mismo
simulador de E33 (bt_neto.py) y la misma señal; DATOS debe ser una carpeta propia (sobrescribe BTC/ETH). No guarda estado: cada corrida recalcula todo desde el inicio."""
import io, os, re, sys, time, zipfile, urllib.request
from datetime import date, timedelta
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
B = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
START, WARM = date(2026, 12, 28), date(2026, 6, 1)     # calentamiento > 100 d de SMA + 60 d de volatilidad

def get(key):
    for i in range(5):
        try:
            z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(f"{B}/{key}", timeout=60).read()))
            return z.read(z.namelist()[0]).decode()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404): return None
            err = e
        except Exception as e: err = e
        time.sleep(1 + i)
    raise err

def download(out, end):
    for c in ("BTC", "ETH"):
        s, txt, d = c + "USDT", [], WARM
        while d <= end:
            nxt = (d.replace(day=1) + timedelta(days=32)).replace(day=1)
            m = get(f"data/spot/monthly/klines/{s}/1d/{s}-1d-{d:%Y-%m}.zip") if nxt <= end else None
            if m: txt.append(m)
            else:
                while d < nxt and d <= end:
                    x = get(f"data/spot/daily/klines/{s}/1d/{s}-1d-{d}.zip")
                    if x: txt.append(x)
                    d += timedelta(days=1)
            d = nxt
        body = "\n".join(t.rstrip("\n") for t in txt) + "\n"
        open(f"{out}/{c}_spot.csv", "w").write(body)
        # bt.py carga también perps y funding; estas reglas son solo spot: se le da un relleno que no usa ninguna señal
        open(f"{out}/{c}_perp.csv", "w").write(body); open(f"{out}/{c}_fund.csv", "w").write("1700000000000,8,0\n")

def last_common(out):
    ends = []
    for c in ("BTC", "ETH"):
        ts = [int(l.split(",")[0]) for l in open(f"{out}/{c}_spot.csv") if l[:1].isdigit()]
        days = pd.DatetimeIndex([pd.Timestamp(t // 1000 if t > 1e14 else t, unit="ms").normalize() for t in ts])
        full = pd.date_range(WARM, days.max())
        if len(days.unique()) != len(full): sys.exit(f"HUECO de datos en {c}: {list(full.difference(days))[:5]}")
        ends.append(days.max())
    return min(ends)

def main():
    data, out = sys.argv[1:3]
    end = date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else date.today() - timedelta(days=1)
    download(data, end); last = last_common(data)
    if (end - last.date()).days > 2: sys.exit(f"DATOS VIEJOS: último cierre {last.date()}, pedido {end}")
    src = open(f"{HERE}/bt_neto.py").read(); src = src[:src.index("\nST=[")]
    for a, b in ((re.search(r'coins="[^"]+"', src).group(0), 'coins="BTC ETH"'),
                 ('"hold":("2023-07-01","2026-12-14")', f'"hold":("{START}","{last.date()}")'),
                 ('pd.date_range("2019-08-01","2026-12-14")', f'pd.date_range("{WARM}","{last.date()}")')):
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    sys.argv = ["bt.py", data, "hold"]; g = {}; exec(compile(src, "bt.py", "exec"), g)
    SP = g["SP"]
    def e39b(t):
        w = g["S5d"](t)
        if not w: return w
        (k, a), = w; s = SP[a].loc[:t].pct_change(fill_method=None).iloc[-60:].fillna(0).std() * 365 ** .5
        return {(k, a): min(1.0, .40 / s)}
    ma = SP.rolling(100).mean().loc[last]; r30 = (SP / SP.shift(30) - 1).loc[last]
    print("último cierre", last.date()); print(pd.DataFrame({"cierre": SP.loc[last], "SMA100": ma.round(1), "ret30_%": (r30 * 100).round(1)}).to_string())
    print("objetivo E39-B con ese cierre (se aplica solo los lunes):", e39b(last) or "efectivo")
    if last.date() < START: print("todavía sin días prospectivos (arranca", START, ")"); return
    first, mon, sim, rows = g["first"], g["mon"], g["sim"], []
    for n, fn, rb in (("BTC", g["B_btc"], first(lambda t: False)), ("S5b", g["S5"](100), lambda t: True), ("E39-B", e39b, first(mon))):
        z = sim(fn, rb, n); rows.append(dict(id=n, dias=len(z["r"]), V=round(z["V"], 2), DD=round(z["dd"] * 100, 1), n_op=z["n"], cerradas=z["closed"],
            acierto=round(z["wr"] * 100, 1), EV=round(z["ev"], 3), PF=round(z["pf"], 2), expo=round(z["expo"], 2)))
    o = pd.DataFrame(rows); print(o.to_string()); o.to_csv(out, index=False)

if __name__ == "__main__": main()

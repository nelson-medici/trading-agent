"""Descarga E33 con reintentos y control de meses faltantes (dl.py original traga errores: `except: pass`)."""
import sys, re, time, concurrent.futures as cf
src = open("dl.py").read(); src = src[:src.index("def run(j)")]
g = {}; exec(src, g); ls, get, jobs, OUT = g["ls"], g["get"], g["jobs"], g["OUT"]
def retry(f, *a):
    for i in range(6):
        try: return f(*a)
        except Exception as e: err = e; time.sleep(1 + i)
    raise err
rx = re.compile(r"-(2019-(0[89]|1[0-2])|202[0-6]-\d\d)(-\d\d)?\.zip$")
with cf.ThreadPoolExecutor(24) as ex:
    L = list(ex.map(lambda j: [k for k in retry(ls, j[2]) if rx.search(k)], jobs))
    F = {k: ex.submit(retry, get, k) for ks in L for k in ks}
    bad = 0
    for (c, kind, _), ks in zip(jobs, L):
        with open(f"{OUT}/{c}_{kind}.csv", "w") as f:
            for k in sorted(ks):
                try: f.write(F[k].result().rstrip("\n") + "\n")
                except Exception as e: bad += 1; print("FALTA", k, e)
        m = sorted(rx.search(k).group(1) for k in ks) if kind in ("spot", "perp", "fund") else []
        gaps = 0
        if m:
            y0, m0 = map(int, m[0].split("-")); y1, m1 = map(int, m[-1].split("-")); gaps = (y1 - y0) * 12 + m1 - m0 + 1 - len(m)
        if gaps: print("HUECO", c, kind, gaps)
print("archivos", len(F), "fallidos", bad)

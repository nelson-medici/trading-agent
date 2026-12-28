"""Extracción determinística de señales desde el texto de un mensaje (E37).

Devuelve siempre un dict con 'status':
  ok            señal operable (kind 'fixed' o 'conditional')
  untradeable   setup que no es un par USDT (dominancia, ETH/BTC, %)
  unparsed      parece una señal pero no se pudo extraer sin ambigüedad
  result_claim  el canal anuncia un resultado (no es señal prospectiva)
  not_signal    nada de lo anterior
"""
from __future__ import annotations

import re

PARSER_VERSION = "e37-p2"

NUM = r"(?<![A-Za-z\d.])(\d+(?:\.\d+)?)(?![\d.]*\s*%)(?!\s*\))(?!\s*:)(?![\d.]*\s*[xX]\b)"
_num_re = re.compile(NUM)
STOP_KW = r"(?:stop\s*-?\s*loss|stop\s+targets?|stoploss|\bSL\b)"
TP_KW = r"(?<!entry )(?<!stop )(?:take\s*-?\s*profit\s+targets?|targets?|\bTPs?\b)"
ENTRY_KW = r"(?:entry\s+(?:targets?|zone|price)|entry|buy\s+zone)"

RESULT_RE = re.compile(r"(target\s*\d*\s*:?\s*[\d.]+\s*\$?\s*✅|\d+(?:\.\d+)?\s*%\s*profit|all\s+take-?profit\s+targets?\s+achieved|target\s*\d?\s*(hit|reached|done|achieved)|profit:\s*\d|✅.*profit|booked)", re.I)
UNTRADEABLE_SYMS = {"BTC.D", "USDT.D", "TOTAL", "TOTAL2", "TOTAL3", "OTHERS", "DXY", "SPX", "GOLD", "XAU", "XAUUSD",
                    "ALTCOINS", "ALTCOIN", "CRYPTOMCAP"}


def _nums(s: str) -> list[float]:
    return [float(x) for x in _num_re.findall(s)]


def _norm(text: str) -> str:
    t = text.replace("\u2014", "-").replace("\u2013", "-").replace("$ ", " ")
    t = re.sub(r"(\d),(\d{3})(?!\d)", r"\1\2", t)  # 64,600 -> 64600
    return t


def _symbol(t: str) -> str | None:
    for pat in (r"#\s*([A-Z0-9]{2,15})\s*/\s*USDT\b", r"#\s*([A-Z0-9]{2,15}?)USDT\b", r"\b([A-Z0-9]{2,15})/USDT\b",
                r"\b([A-Z0-9]{2,15}?)USDT\b", r"#([A-Z0-9]{2,15})\b"):
        m = re.search(pat, t)
        if m:
            s = m.group(1).upper()
            if s.endswith("USDT"):
                s = s[:-4]
            return s + "USDT"
    return None


def _side(t: str) -> str | None:
    if re.search(r"\b(long|buy)\b", t, re.I) and not re.search(r"\bshort\b", t, re.I):
        return "long"
    if re.search(r"\b(short|sell)\b", t, re.I) and not re.search(r"\blong\b", t, re.I):
        return "short"
    return None


def _section(t: str, start_kw: str, end_kws: list[str]) -> str | None:
    m = re.search(start_kw, t, re.I)
    if not m:
        return None
    rest = t[m.end():]
    end = len(rest)
    for kw in end_kws:
        e = re.search(kw, rest, re.I)
        if e and e.start() < end:
            end = e.start()
    return rest[:end]


def parse_fixed(text: str) -> dict:
    t = _norm(text)
    has_entry = re.search(ENTRY_KW, t, re.I)
    has_tp = re.search(TP_KW, t, re.I)
    if not (has_entry and has_tp):
        return {"status": "not_signal"}
    sym = _symbol(t)
    side = _side(t)
    lev_kw = r"leverage|amount|exchange|signal type|\bmargin\b|cross|isolated"
    entry_s = _section(t, ENTRY_KW, [TP_KW, STOP_KW, lev_kw])
    tp_s = _section(t, TP_KW, [STOP_KW, lev_kw, ENTRY_KW])
    sl_s = _section(t, STOP_KW, [TP_KW, lev_kw, ENTRY_KW, r"\n\s*\n"])
    entry = _nums(entry_s or "")
    tps = _nums(tp_s or "")[:6]
    sl = _nums(sl_s or "")[:1]
    if not sym or not entry or not tps:
        return {"status": "unparsed", "why": "faltan simbolo/entrada/objetivos"}
    lo, hi = min(entry[:2]), max(entry[:2])
    mid = (lo + hi) / 2
    infer = "long" if tps[0] > mid else "short"
    if side is None:
        side = infer
    if side != infer:
        return {"status": "unparsed", "why": "lado contradice objetivos"}
    stop = sl[0] if sl else None
    if stop is not None and ((side == "long" and stop >= lo) or (side == "short" and stop <= hi)):
        return {"status": "unparsed", "why": "stop del lado equivocado"}
    mono = all(b > a for a, b in zip(tps, tps[1:])) if side == "long" else all(b < a for a, b in zip(tps, tps[1:]))
    if not mono:
        return {"status": "unparsed", "why": "objetivos no monotonos"}
    if max(abs(x / mid - 1) for x in tps + ([stop] if stop else [])) > 1.0:
        return {"status": "unparsed", "why": "niveles a mas de 100 % de la entrada"}
    return {"status": "ok", "kind": "fixed", "symbol": sym, "side": side, "entry_lo": lo, "entry_hi": hi,
            "targets": tps, "stop": stop}


COND_TARGET = re.compile(
    r"(?:and this\s+|(?<=\d)\s+|(?<=\d%)\s+)(?:pushes|opens|drops|sends|targets|takes|moves|pulls|puts|could push|likely pushes|extends)"
    r"(?:\s+(?:price|it|the move))?(?:\s+(?:toward|towards|to|into|back to|down to|up to))?\s+(?:the\s+[\w ]+?\s+(?:near|at)\s+)?"
    r"(\d+(?:\.\d+)?)(\s*%)?", re.I)
TRIGGER_VERB = re.compile(r"\b(reclaim|break|breaks|clear|flip|lose|loses|push above|push through|close above|close below|get above|get back above)\b", re.I)
TF_WORD = r"(\d{1,2}[hHdDwW]|daily|weekly|monthly)"
INVALID = re.compile(r"\b" + TF_WORD + r"\s+close\s+(?:back\s+)?(below|above|under|over)\s+(\d+(?:\.\d+)?)(\s*%)?", re.I)
TRIGGER_TF = re.compile(r"\b" + TF_WORD + r"\s+close\s+(?:back\s+)?(?:above|below|under|over)", re.I)


def tf_norm(w: str) -> str:
    w = w.lower()
    return {"daily": "1d", "weekly": "1w", "monthly": "1M", "1w": "1w"}.get(w, w)


def parse_conditional(text: str) -> dict:
    t = _norm(text)
    mt = COND_TARGET.search(t)
    inv_pos = t.lower().find("invalidat")
    mis = [m for m in INVALID.finditer(t) if inv_pos >= 0 and m.end() <= inv_pos and (mt is None or m.start() > mt.end())]
    mi = mis[-1] if mis else None
    if not (mt and mi):
        return {"status": "not_signal"}
    msym = re.search(r"\$([A-Z0-9]{2,15}(?:\.[A-Z])?(?:/[A-Z]{3,4})?)", t)
    sym = msym.group(1) if msym else None
    if mt.group(2) or mi.group(4) or sym is None or "/" in (sym or "") or sym in UNTRADEABLE_SYMS or (sym or "").endswith(".D"):
        return {"status": "untradeable", "symbol_raw": sym}
    sym = sym.upper()
    target = float(mt.group(1))
    # condición = texto de la misma oración antes de "and this"
    sent_start = max(t.rfind(".", 0, mt.start() - 1) + 1, t.rfind("\n", 0, mt.start()) + 1)
    # una oración puede contener decimales: retroceder hasta un ". " real
    m_sent = None
    for m in re.finditer(r"(?:^|[.!?]\s+|\n)(?=[A-Z])", t[: mt.start()]):
        m_sent = m
    if m_sent is not None:
        sent_start = m_sent.end()
    cond = t[sent_start: mt.start()]
    cond_nums = _nums(cond)
    trig_m = TRIGGER_VERB.search(cond)
    trigger = None
    if trig_m:
        after = _nums(cond[trig_m.end():])
        if not after:
            return {"status": "unparsed", "why": "verbo de gatillo sin nivel"}
        trigger = after[0]
    elif not cond_nums:
        return {"status": "unparsed", "why": "condicion sin niveles"}
    mtt = TRIGGER_TF.search(cond)
    trig_tf = tf_norm(mtt.group(1)) if (mtt and trigger is not None) else "1h"
    ref = trigger if trigger is not None else cond_nums[-1]
    side = "long" if target > ref else "short"
    inval = float(mi.group(3))
    inval_dir = mi.group(2).lower()
    if (side == "long" and (inval >= ref or inval_dir in ("above", "over"))) or \
       (side == "short" and (inval <= ref or inval_dir in ("below", "under"))):
        return {"status": "unparsed", "why": "invalidacion incoherente con el lado"}
    if abs(target / ref - 1) > 1.0 or abs(inval / ref - 1) > 1.0:
        return {"status": "unparsed", "why": "niveles a mas de 100 %"}
    near = re.search(r"trading (?:near|around|at)\s+(\d+(?:\.\d+)?)", t, re.I)
    return {"status": "ok", "kind": "conditional", "symbol": sym + "USDT", "side": side,
            "trigger": trigger, "targets": [target], "stop": inval, "stop_tf": tf_norm(mi.group(1)), "trigger_tf": trig_tf,
            "price_ref": float(near.group(1)) if near else None}


SETUP_HINT = re.compile(r"\b(?:hold|stay (?:above|below)|reclaim)\b[^\n]*\btowards?\s+\d", re.I)


def _missed_setup(text: str) -> dict | None:
    """Setup condicional con niveles que no se pudo extraer: se cuenta, nunca se opera."""
    t = _norm(text)
    msym = re.search(r"\$([A-Z0-9]{2,15}(?:\.[A-Z])?(?:/[A-Z]{3,4})?)", t)
    if not msym or not SETUP_HINT.search(t):
        return None
    sym = msym.group(1)
    if "/" in sym or sym in UNTRADEABLE_SYMS or sym.endswith(".D"):
        return {"status": "untradeable", "symbol_raw": sym}
    return {"status": "unparsed", "why": "setup condicional sin invalidacion o gatillo reconocible"}


def parse(text: str) -> dict:
    if not text:
        return {"status": "not_signal", "parser": PARSER_VERSION}
    if re.search(r"VIP\s+ONLY", text, re.I) and re.search(r"signal\s+id", text, re.I) and not RESULT_RE.search(text):
        return {"status": "hidden_signal", "parser": PARSER_VERSION}
    c = parse_conditional(text)
    if c["status"] != "not_signal":
        c["parser"] = PARSER_VERSION
        return c
    f = parse_fixed(text)
    if f["status"] == "not_signal" and RESULT_RE.search(text):
        f = {"status": "result_claim"}
    elif f["status"] in ("ok", "unparsed") and RESULT_RE.search(text) and re.search(r"(achieved|reached|hit|booked)", text, re.I):
        # anuncio de resultado que repite niveles: no es señal nueva
        f = {"status": "result_claim"}
    if f["status"] == "not_signal":
        f = _missed_setup(text) or f
    f["parser"] = PARSER_VERSION
    return f

import sys, pathlib, json
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import collect, ledger, tgscrape, report

def page(msgs):
    parts = []
    for i, t, txt, edited in msgs:
        meta = '<span class="tgme_widget_message_meta"><span class="tgme_widget_message_views">1K</span>' + ('edited ' if edited else '') + \
               f'<a class="tgme_widget_message_date"><time datetime="{t}" class="time">12:00</time></a></span>'
        parts.append(f'<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="chan/{i}">'
                     f'<div class="tgme_widget_message_bubble"><div class="tgme_widget_message_text js-message_text" dir="auto">{txt}</div>'
                     f'<div class="tgme_widget_message_footer compact js-message_footer"><div class="tgme_widget_message_info short js-message_info">{meta}</div></div></div></div></div>')
    return "<html><body>" + "".join(parts) + "</body></html>"


SIG = "Coin: #EDUUSDT<br/>Direction: LONG<br/>Entry: 0.03225$ - 0.03150$<br/>Targets: 0.03300 - 0.03380<br/>Stoploss: 0.03100$"


def test_parse_page_text_and_edit_flag():
    ms = tgscrape.parse_page(page([(5, "2026-12-18T10:00:00+00:00", 'Hola <b>mundo</b> &amp; <i class="emoji"><b>✅</b></i><br/>línea 2', True)]))
    assert ms[0]["id"] == 5 and ms[0]["text"] == "Hola mundo & ✅\nlínea 2" and ms[0]["edited"]
    assert ms[0]["posted_at"] == "2026-12-18T10:00:00+00:00"


def test_collect_new_edit_gone(tmp_path):
    pages = {"p": page([(1, "2026-12-18T10:00:00+00:00", "hola", False), (2, "2026-12-18T10:05:00+00:00", SIG, False)])}
    fetch = lambda h, before=None: pages["p"]
    mp, sp = str(tmp_path / "m.jsonl"), str(tmp_path / "s.jsonl")
    st = {}
    ev, sig, _ = collect.collect_channel("chan", st, "2026-12-18T10:06:00+00:00", backfill=False, fetch=fetch)
    ledger.append(mp, ev); ledger.append(sp, sig)
    assert [e["ev"] for e in ev] == ["new", "new"] and len(sig) == 1 and sig[0]["status"] == "ok"
    # segunda corrida: mensaje 2 editado, se publica 3, el 1 sigue
    pages["p"] = page([(1, "2026-12-18T10:00:00+00:00", "hola", False), (2, "2026-12-18T10:05:00+00:00", SIG.replace("0.03380", "0.03400"), True),
                       (3, "2026-12-18T11:00:00+00:00", "nuevo", False)])
    st = collect.state_from(ledger.read(mp))
    ev, sig, _ = collect.collect_channel("chan", st, "2026-12-18T11:01:00+00:00", backfill=False, fetch=fetch)
    ledger.append(mp, ev)
    assert sorted(e["ev"] for e in ev) == ["edit", "new"]
    # tercera: el 2 desaparece (borrado)
    pages["p"] = page([(1, "2026-12-18T10:00:00+00:00", "hola", False), (3, "2026-12-18T11:00:00+00:00", "nuevo", False)])
    st = collect.state_from(ledger.read(mp))
    ev, sig, _ = collect.collect_channel("chan", st, "2026-12-18T12:00:00+00:00", backfill=False, fetch=fetch)
    assert [(e["ev"], e["id"]) for e in ev] == [("gone", 2)]
    ledger.append(mp, ev)
    assert ledger.verify(mp) == (True, 5)


def test_ledger_tamper_detected(tmp_path):
    p = str(tmp_path / "x.jsonl")
    ledger.append(p, [{"a": 1}, {"a": 2}, {"a": 3}])
    lines = open(p).read().splitlines()
    r = json.loads(lines[1]); r["a"] = 99; lines[1] = json.dumps(r, sort_keys=True)
    open(p, "w").write("\n".join(lines) + "\n")
    assert ledger.verify(p) == (False, 1)


def test_bh_and_wilson():
    assert report.bh({"a": 0.01, "b": 0.04, "c": 0.5}, 0.10) == {"a": True, "b": True, "c": False}
    lo, hi = report.wilson(5, 10)
    assert 0.23 < lo < 0.24 and 0.76 < hi < 0.77
    assert report.max_dd([0.1, -0.05, -0.1, 0.2]) == -0.15000000000000002 or abs(report.max_dd([0.1, -0.05, -0.1, 0.2]) + 0.15) < 1e-12


def test_reply_quote_is_not_the_text():
    html = page([(9, "2026-12-18T10:00:00+00:00", "texto real", False)]).replace(
        '<div class="tgme_widget_message_bubble">',
        '<div class="tgme_widget_message_bubble"><a class="tgme_widget_message_reply"><div class="tgme_widget_message_text js-message_reply_text" dir="auto">cita vieja…</div></a>')
    ms = tgscrape.parse_page(html)
    assert ms[0]["text"] == "texto real"

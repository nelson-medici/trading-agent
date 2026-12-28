import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from signals import parse

WSQ = "Coin: #EDUUSDT\nDirection: LONG\nLeverage: 10x\nEntry: 0.03225$ - 0.03150$\nTargets: 0.03300 - 0.03380 - 0.03480 - 0.03600 - 0.03750 - 0.04000$\nStoploss: 0.03100$"
CS = "➡️ SHORT BTCUSDT\n❇️ Entry: 64600.00000000 - 65892.00000000\n☑️ Target 1: 63308.00000000\n☑️ Target 2: 62016.00000000\n☑️ Target 3: 60724.00000000\n☑️ Target 4: 59432.00000000\n⛔ Stoploss: 66660.92000000\n💫 Leverage : 15x"
MYC = ("⚡⚡ #PORTAL/USDT ⚡⚡\nExchanges: KuCoin Futures, Binance Futures\nSignal Type: Breakout (Long)\nLeverage: Isolated (10.0X)\nAmount: 15.0%\n\n"
       "Entry Targets:\n1) 0.01435 - 100.0%\n\nTake-Profit Targets:\n1) 0.01463 - 50.0%\n2) 0.01493 - 20.0%\n3) 0.01549 - 15.0%\n4) 0.01600 - 15.0%\n\nStop Targets:\n1) 0.01366 - 100.0%")
BK_LONG = ("VIP MARKET UPDATE: $ARB\n➖➖➖➖➖➖➖\n$ARB is trading near 0.1004 and keeps bouncing off the rising trendline on the 4h, the one drawn from the Dec 5 low. "
           "Price has tested it several times since and buyers have defended it each time, with price now back near the top of the range.\n"
           "Hold the trendline and reclaim 0.1040 and this pushes toward 0.1100. A 4h close below 0.0940 would invalidate this.\n➖➖➖➖➖➖➖\n- Binance Killers®")
BK_TRX = ("VIP MARKET UPDATE: $TRX\n$TRX is trading near 0.279 and bounced off the lower line of the large triangle on the weekly. "
          "Hold 0.2600 and reclaim 0.3000 and this pushes toward 0.3400. A weekly close below 0.2500 would invalidate this.")
BK_DOM = ("VIP MARKET UPDATE: $BTC.D\nStay below 58.5% and lose 57.0% and this opens 56.6%, with altcoins the main beneficiary. "
          "A daily close back above 58.5% would invalidate this.")
BK_HOLD = "$SOL is trading near 140.5 after a sweep. Hold 135.0 and this opens 152.0, with 160.0 next. A daily close below 128.0 would invalidate this."
BK_SHORT = "$DOGE is trading near 0.1300 under resistance. Lose 0.1250 and this drops toward 0.1100. A 4h close above 0.1350 would invalidate this."
RESULT = "Binance Futures, ByBit USDT\n#BARD/USDT All take-profit targets achieved 😎\nProfit: 190.0351% 📈\nPeriod: 12 Hours 32 Minutes ⏰"


def test_wsq():
    s = parse(WSQ)
    assert s["status"] == "ok" and s["symbol"] == "EDUUSDT" and s["side"] == "long"
    assert (s["entry_lo"], s["entry_hi"]) == (0.0315, 0.03225)
    assert s["targets"] == [0.033, 0.0338, 0.0348, 0.036, 0.0375, 0.04] and s["stop"] == 0.031


def test_coin_signals_short():
    s = parse(CS)
    assert s["status"] == "ok" and s["symbol"] == "BTCUSDT" and s["side"] == "short"
    assert s["targets"] == [63308, 62016, 60724, 59432] and s["stop"] == 66660.92
    assert (s["entry_lo"], s["entry_hi"]) == (64600, 65892)


def test_cornix_percentages_ignored():
    s = parse(MYC)
    assert s["status"] == "ok" and s["symbol"] == "PORTALUSDT" and s["side"] == "long"
    assert s["entry_lo"] == s["entry_hi"] == 0.01435
    assert s["targets"] == [0.01463, 0.01493, 0.01549, 0.016] and s["stop"] == 0.01366


def test_bk_conditional_long():
    s = parse(BK_LONG)
    assert s["status"] == "ok" and s["kind"] == "conditional" and s["symbol"] == "ARBUSDT"
    assert s["side"] == "long" and s["trigger"] == 0.104 and s["targets"] == [0.11]
    assert s["stop"] == 0.094 and s["stop_tf"] == "4h" and s["price_ref"] == 0.1004


def test_bk_weekly():
    s = parse(BK_TRX)
    assert s["status"] == "ok" and s["trigger"] == 0.3 and s["targets"] == [0.34] and s["stop_tf"] == "1w" and s["stop"] == 0.25


def test_bk_dominance_untradeable():
    assert parse(BK_DOM)["status"] == "untradeable"


def test_bk_hold_only_no_trigger():
    s = parse(BK_HOLD)
    assert s["status"] == "ok" and s["trigger"] is None and s["side"] == "long" and s["targets"] == [152.0] and s["stop"] == 128.0


def test_bk_short():
    s = parse(BK_SHORT)
    assert s["status"] == "ok" and s["side"] == "short" and s["trigger"] == 0.125 and s["targets"] == [0.11] and s["stop"] == 0.135 and s["stop_tf"] == "4h"


def test_result_claim():
    assert parse(RESULT)["status"] == "result_claim"


def test_not_signal():
    assert parse("Merry Christmas! Join our VIP today")["status"] == "not_signal"


def test_wrong_side_stop_unparsed():
    bad = WSQ.replace("Stoploss: 0.03100$", "Stoploss: 0.03500$")
    assert parse(bad)["status"] == "unparsed"


BK_FIL = ("VIP MARKET UPDATE: $FIL\n$FIL is trading near 0.393 and pressing against the upper line of the triangle on the 4h, after bouncing off the rising lower line. "
          "Price is getting tighter toward the apex, and a break above the upper line is in play.\n\nHold 0.3740 and a 4h close above 0.4000 pushes toward 0.4200. A 4h close below 0.3660 would invalidate this.")
BK_QNT = ("$QNT is trading near 116 and sitting on the rising lower line of the large triangle on the 8h. "
          "Hold the lower line and break above 130 and this pushes toward 153. A 8h close below 108 would invalidate this.")
BK_BTC = ("$BTC is trading near 45,500 and getting squeezed inside the triangle on the 4h.\n\n"
          "Hold the lower line and break above 46,000 and this pushes toward 48,300. A 4h close below 43,700 would invalidate this.")
BK_DXY = ("VIP MARKET UPDATE: $DXY\nThe US Dollar Index is near 106.3. Stay below the trendline and a weekly close under 105.00 pushes toward 103.00, "
          "which would favor altcoins. A weekly close above 107.00 would invalidate this.")
BK_VIP = "📍SIGNAL ID: #2292📍\n➖➖ [VIP ONLY] ➖➖\nMessage t.me/BKConciergeBot to book your spot before they’re gone!!"
BK_RES = "✅BCH\n📍SIGNAL ID: #2292📍\nCOIN: $BCH/USDT (2-5x)\nDirection: LONG\nTarget 1: 181.0✅\n🔥17.1% Profit (5x)🔥"


def test_bk_close_trigger_without_and_this():
    s = parse(BK_FIL)
    assert s["status"] == "ok" and s["trigger"] == 0.4 and s["trigger_tf"] == "4h" and s["targets"] == [0.42] and s["stop"] == 0.366


def test_bk_8h_and_commas():
    q = parse(BK_QNT)
    assert q["status"] == "ok" and q["trigger"] == 130 and q["stop_tf"] == "8h" and q["trigger_tf"] == "1h"
    b = parse(BK_BTC)
    assert b["status"] == "ok" and b["symbol"] == "BTCUSDT" and b["trigger"] == 46000 and b["targets"] == [48300] and b["stop"] == 43700


def test_bk_dxy_and_vip_and_results():
    assert parse(BK_DXY)["status"] == "untradeable"
    assert parse(BK_VIP)["status"] == "hidden_signal"
    assert parse(BK_RES)["status"] == "result_claim"


def test_p2_missed_setups_are_counted_not_traded():
    eth = ("VIP MARKET UPDATE: $ETH\nHold 1,500 and a monthly close above it pushes toward 2,000. "
           "A monthly close below 1,250 would invalidate this.")
    bnb = ("VIP MARKET UPDATE: $BNB\nHold 445 and reclaim 470 and this pushes toward 500. "
           "Losing the rising trendline near 445 would invalidate this.")
    btc = ("VIP MARKET UPDATE: $BTC\nHold 47,000 into the close and this pushes toward 58,000, the open of the 6M candle. "
           "A 6M close below 47,000 would invalidate this.")
    for t in (eth, bnb, btc):
        assert parse(t)["status"] == "unparsed"


def test_p2_market_indices_untradeable():
    assert parse(BK_LONG.replace("$ARB", "$ALTCOINS"))["status"] == "untradeable"
    assert parse("$CRYPTOMCAP\nHold 1.68T and break 1.80T and this pushes toward 1.9T. "
                 "An 8h close below 1.65T would invalidate this.")["status"] == "untradeable"

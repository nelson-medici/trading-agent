(() => {
  // portal/lib/chartPatterns.ts
  function findPivots(candles, lookback = 3) {
    const highs = [];
    const lows = [];
    for (let i = lookback; i < candles.length - lookback; i++) {
      let isHigh = true, isLow = true;
      for (let j = i - lookback; j <= i + lookback; j++) {
        if (j === i) continue;
        if (candles[j].high >= candles[i].high) isHigh = false;
        if (candles[j].low <= candles[i].low) isLow = false;
      }
      if (isHigh) highs.push({ idx: i, price: candles[i].high, time: candles[i].time });
      if (isLow) lows.push({ idx: i, price: candles[i].low, time: candles[i].time });
    }
    return { highs, lows };
  }
  function pctDiff(a, b) {
    return Math.abs(a - b) / Math.max(a, b) * 100;
  }
  function slope(p1, p2) {
    if (p2.idx === p1.idx) return 0;
    return (p2.price - p1.price) / (p2.idx - p1.idx);
  }
  function detectFlag(candles, pivots) {
    if (candles.length < 30) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    for (let poleEnd = n - 8; poleEnd >= n - 20 && poleEnd >= 10; poleEnd--) {
      for (let poleStart = poleEnd - 5; poleStart >= poleEnd - 15 && poleStart >= 0; poleStart--) {
        const poleHeight = candles[poleEnd].high - candles[poleStart].low;
        const polePct = poleHeight / candles[poleStart].low * 100;
        if (polePct < 2) continue;
        const poleLen = poleEnd - poleStart;
        if (poleLen < 3 || poleLen > 12) continue;
        const flagCandles = candles.slice(poleEnd, n);
        if (flagCandles.length < 3) continue;
        const flagHighs = flagCandles.map((c) => c.high);
        const flagLows = flagCandles.map((c) => c.low);
        const flagMax = Math.max(...flagHighs);
        const flagMin = Math.min(...flagLows);
        const flagRange = (flagMax - flagMin) / flagMax * 100;
        if (flagRange > polePct * 0.6) continue;
        const retrace = (candles[poleEnd].high - flagMin) / poleHeight;
        if (retrace > 0.5) continue;
        const flagMidIdx = Math.floor(flagCandles.length / 2);
        const firstHalf = flagCandles.slice(0, flagMidIdx);
        const secondHalf = flagCandles.slice(flagMidIdx);
        const fhAvg = firstHalf.reduce((s, c) => s + c.close, 0) / firstHalf.length;
        const shAvg = secondHalf.reduce((s, c) => s + c.close, 0) / secondHalf.length;
        if (shAvg < fhAvg) {
          const breakoutLevel = flagMax;
          const confirmed = price > breakoutLevel;
          const target = breakoutLevel + poleHeight;
          const stop = flagMin;
          const poleStartTime = candles[poleStart].time;
          const poleEndTime = candles[poleEnd].time;
          const flagEndTime = candles[n - 1].time;
          return {
            name: "Bandera Alcista",
            nameEn: "Bull Flag",
            type: "continuation",
            bias: "bullish",
            status: confirmed ? "confirmed" : "forming",
            confidence: confirmed ? 75 : 55,
            entry: breakoutLevel,
            stop,
            target,
            lines: [
              // Flagpole
              { points: [
                { time: poleStartTime, value: candles[poleStart].low },
                { time: poleEndTime, value: candles[poleEnd].high }
              ], color: "#10b981", lineWidth: 2 },
              // Flag channel upper
              { points: [
                { time: poleEndTime, value: flagMax },
                { time: flagEndTime, value: flagMax - (flagMax - flagMin) * 0.3 }
              ], color: "#6366f1", lineWidth: 1, style: "dashed" },
              // Flag channel lower
              { points: [
                { time: candles[poleEnd + 1]?.time ?? poleEndTime, value: flagMin + (flagMax - flagMin) * 0.2 },
                { time: flagEndTime, value: flagMin }
              ], color: "#6366f1", lineWidth: 1, style: "dashed" }
            ],
            projectionLine: {
              points: [
                { time: flagEndTime, value: breakoutLevel },
                { time: flagEndTime, value: target }
              ],
              color: "#10b98180",
              lineWidth: 2,
              style: "dotted"
            },
            description: `Asta: ${polePct.toFixed(1)}%. Target: $${target.toFixed(2)} (+${((target - price) / price * 100).toFixed(1)}%)`
          };
        }
        if (shAvg > fhAvg && candles[poleEnd].low < candles[poleStart].high) {
          const poleHeightDown = candles[poleStart].high - candles[poleEnd].low;
          const polePctDown = poleHeightDown / candles[poleStart].high * 100;
          if (polePctDown < 2) continue;
          const breakoutLevel = flagMin;
          const confirmed = price < breakoutLevel;
          const target = breakoutLevel - poleHeightDown;
          const stop = flagMax;
          return {
            name: "Bandera Bajista",
            nameEn: "Bear Flag",
            type: "continuation",
            bias: "bearish",
            status: confirmed ? "confirmed" : "forming",
            confidence: confirmed ? 75 : 55,
            entry: breakoutLevel,
            stop,
            target,
            lines: [
              { points: [
                { time: candles[poleStart].time, value: candles[poleStart].high },
                { time: candles[poleEnd].time, value: candles[poleEnd].low }
              ], color: "#ef4444", lineWidth: 2 },
              { points: [
                { time: candles[poleEnd].time, value: flagMin },
                { time: candles[n - 1].time, value: flagMin + (flagMax - flagMin) * 0.3 }
              ], color: "#6366f1", lineWidth: 1, style: "dashed" },
              { points: [
                { time: candles[poleEnd + 1]?.time ?? candles[poleEnd].time, value: flagMax - (flagMax - flagMin) * 0.2 },
                { time: candles[n - 1].time, value: flagMax }
              ], color: "#6366f1", lineWidth: 1, style: "dashed" }
            ],
            projectionLine: {
              points: [
                { time: candles[n - 1].time, value: breakoutLevel },
                { time: candles[n - 1].time, value: target }
              ],
              color: "#ef444480",
              lineWidth: 2,
              style: "dotted"
            },
            description: `Asta bajista: ${polePctDown.toFixed(1)}%. Target: $${target.toFixed(2)} (${((target - price) / price * 100).toFixed(1)}%)`
          };
        }
      }
    }
    return null;
  }
  function detectDoubleTopBottom(candles, pivots) {
    const n = candles.length;
    const price = candles[n - 1].close;
    const results = [];
    if (pivots.highs.length >= 2) {
      const h = pivots.highs;
      for (let i = 0; i < h.length - 1; i++) {
        const top1 = h[i];
        const top2 = h[i + 1];
        if (pctDiff(top1.price, top2.price) > 1.5) continue;
        if (top2.idx - top1.idx < 5) continue;
        let valleyPrice = Infinity;
        for (let j = top1.idx + 1; j < top2.idx; j++) {
          if (candles[j].low < valleyPrice) valleyPrice = candles[j].low;
        }
        const neckline = valleyPrice;
        const height = Math.max(top1.price, top2.price) - neckline;
        if (height / neckline * 100 < 1) continue;
        const confirmed = price < neckline;
        const target = neckline - height;
        results.push({
          name: "Doble Techo",
          nameEn: "Double Top",
          type: "reversal",
          bias: "bearish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 80 : 60,
          entry: neckline,
          stop: Math.max(top1.price, top2.price),
          target,
          neckline,
          lines: [
            { points: [
              { time: top1.time, value: top1.price },
              { time: top2.time, value: top2.price }
            ], color: "#ef4444", lineWidth: 2 },
            { points: [
              { time: top1.time, value: neckline },
              { time: top2.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: confirmed ? {
            points: [
              { time: top2.time, value: neckline },
              { time: candles[Math.min(top2.idx + 20, n - 1)].time, value: target }
            ],
            color: "#ef444480",
            lineWidth: 2,
            style: "dotted"
          } : void 0,
          description: `Techos en ~$${((top1.price + top2.price) / 2).toFixed(2)}. Neckline: $${neckline.toFixed(2)}`
        });
      }
    }
    if (pivots.lows.length >= 2) {
      const l = pivots.lows;
      for (let i = 0; i < l.length - 1; i++) {
        const bot1 = l[i];
        const bot2 = l[i + 1];
        if (pctDiff(bot1.price, bot2.price) > 1.5) continue;
        if (bot2.idx - bot1.idx < 5) continue;
        let peakPrice = -Infinity;
        for (let j = bot1.idx + 1; j < bot2.idx; j++) {
          if (candles[j].high > peakPrice) peakPrice = candles[j].high;
        }
        const neckline = peakPrice;
        const height = neckline - Math.min(bot1.price, bot2.price);
        if (height / neckline * 100 < 1) continue;
        const confirmed = price > neckline;
        const target = neckline + height;
        results.push({
          name: "Doble Piso",
          nameEn: "Double Bottom",
          type: "reversal",
          bias: "bullish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 80 : 60,
          entry: neckline,
          stop: Math.min(bot1.price, bot2.price),
          target,
          neckline,
          lines: [
            { points: [
              { time: bot1.time, value: bot1.price },
              { time: bot2.time, value: bot2.price }
            ], color: "#10b981", lineWidth: 2 },
            { points: [
              { time: bot1.time, value: neckline },
              { time: bot2.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: confirmed ? {
            points: [
              { time: bot2.time, value: neckline },
              { time: candles[Math.min(bot2.idx + 20, n - 1)].time, value: target }
            ],
            color: "#10b98180",
            lineWidth: 2,
            style: "dotted"
          } : void 0,
          description: `Pisos en ~$${((bot1.price + bot2.price) / 2).toFixed(2)}. Neckline: $${neckline.toFixed(2)}`
        });
      }
    }
    return results;
  }
  function detectWedge(candles, pivots) {
    const results = [];
    if (pivots.highs.length < 3 || pivots.lows.length < 3) return results;
    const n = candles.length;
    const price = candles[n - 1].close;
    for (let hi = 0; hi < pivots.highs.length - 1 && results.length < 2; hi++) {
      for (let li = 0; li < pivots.lows.length - 1 && results.length < 2; li++) {
        const h1 = pivots.highs[hi];
        const h2 = pivots.highs[hi + 1];
        const l1 = pivots.lows[li];
        const l2 = pivots.lows[li + 1];
        const startIdx = Math.min(h1.idx, l1.idx);
        const endIdx = Math.max(h2.idx, l2.idx);
        if (endIdx - startIdx < 8) continue;
        if (endIdx - startIdx > candles.length * 0.7) continue;
        const hSlope = slope(h1, h2);
        const lSlope = slope(l1, l2);
        if (hSlope > 0 && lSlope > 0) {
          const hRange = h2.price - h1.price;
          const lRange = l2.price - l1.price;
          if (lRange > hRange * 1.2) {
            const breakoutLevel = l2.price;
            const height = h2.price - l2.price;
            if (height / l2.price * 100 < 1.5) continue;
            const target = breakoutLevel - height;
            const confirmed = price < breakoutLevel;
            results.push({
              name: "Cu\xF1a Ascendente",
              nameEn: "Rising Wedge",
              type: "reversal",
              bias: "bearish",
              status: confirmed ? "confirmed" : "forming",
              confidence: confirmed ? 70 : 50,
              entry: breakoutLevel,
              stop: h2.price,
              target,
              lines: [
                { points: [{ time: h1.time, value: h1.price }, { time: h2.time, value: h2.price }], color: "#ef4444", lineWidth: 2 },
                { points: [{ time: l1.time, value: l1.price }, { time: l2.time, value: l2.price }], color: "#ef4444", lineWidth: 2 }
              ],
              projectionLine: {
                points: [{ time: h2.time, value: breakoutLevel }, { time: candles[Math.min(h2.idx + 15, n - 1)].time, value: target }],
                color: "#ef444460",
                lineWidth: 2,
                style: "dotted"
              },
              description: `Cu\xF1a ascendente convergente. Breakout bajista por debajo de $${breakoutLevel.toFixed(2)}`
            });
            continue;
          }
        }
        if (hSlope < 0 && lSlope < 0) {
          const hRange = Math.abs(h2.price - h1.price);
          const lRange = Math.abs(l2.price - l1.price);
          if (hRange > lRange * 1.2) {
            const breakoutLevel = h2.price;
            const height = h2.price - l2.price;
            if (height / h2.price * 100 < 1.5) continue;
            const target = breakoutLevel + height;
            const confirmed = price > breakoutLevel;
            results.push({
              name: "Cu\xF1a Descendente",
              nameEn: "Falling Wedge",
              type: "reversal",
              bias: "bullish",
              status: confirmed ? "confirmed" : "forming",
              confidence: confirmed ? 70 : 50,
              entry: breakoutLevel,
              stop: l2.price,
              target,
              lines: [
                { points: [{ time: h1.time, value: h1.price }, { time: h2.time, value: h2.price }], color: "#10b981", lineWidth: 2 },
                { points: [{ time: l1.time, value: l1.price }, { time: l2.time, value: l2.price }], color: "#10b981", lineWidth: 2 }
              ],
              projectionLine: {
                points: [{ time: h2.time, value: breakoutLevel }, { time: candles[Math.min(h2.idx + 15, n - 1)].time, value: target }],
                color: "#10b98160",
                lineWidth: 2,
                style: "dotted"
              },
              description: `Cu\xF1a descendente convergente. Breakout alcista por encima de $${breakoutLevel.toFixed(2)}`
            });
          }
        }
      }
    }
    return results;
  }
  function detectHeadShoulders(candles, pivots) {
    const n = candles.length;
    const price = candles[n - 1].close;
    const results = [];
    if (pivots.highs.length >= 3) {
      const h = pivots.highs;
      for (let i = 0; i <= h.length - 3; i++) {
        if (results.length >= 2) break;
        const ls = h[i];
        const head = h[i + 1];
        const rs = h[i + 2];
        if (head.price <= ls.price * 1.01 || head.price <= rs.price * 1.01) continue;
        if (pctDiff(ls.price, rs.price) > 2) continue;
        if (head.idx - ls.idx < 5 || rs.idx - head.idx < 5) continue;
        if (rs.idx - ls.idx > candles.length * 0.6) continue;
        let neck1 = Infinity, neck2 = Infinity;
        for (let j = ls.idx + 1; j < head.idx; j++) {
          if (candles[j].low < neck1) neck1 = candles[j].low;
        }
        for (let j = head.idx + 1; j < rs.idx; j++) {
          if (candles[j].low < neck2) neck2 = candles[j].low;
        }
        const neckline = (neck1 + neck2) / 2;
        const height = head.price - neckline;
        if (height / neckline * 100 < 3) continue;
        const confirmed = price < neckline;
        const target = neckline - height;
        results.push({
          name: "Hombro-Cabeza-Hombro",
          nameEn: "Head & Shoulders",
          type: "reversal",
          bias: "bearish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 85 : 65,
          entry: neckline,
          stop: rs.price,
          target,
          neckline,
          lines: [
            { points: [
              { time: ls.time, value: ls.price },
              { time: head.time, value: head.price },
              { time: rs.time, value: rs.price }
            ], color: "#ef4444", lineWidth: 2 },
            { points: [
              { time: ls.time, value: neckline },
              { time: rs.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: {
            points: [
              { time: rs.time, value: neckline },
              { time: candles[Math.min(rs.idx + 15, n - 1)].time, value: target }
            ],
            color: "#ef444480",
            lineWidth: 2,
            style: "dotted"
          },
          description: `Cabeza: $${head.price.toFixed(2)}. Hombros: ~$${((ls.price + rs.price) / 2).toFixed(2)}`
        });
      }
    }
    if (pivots.lows.length >= 3) {
      const l = pivots.lows;
      for (let i = 0; i <= l.length - 3; i++) {
        if (results.length >= 2) break;
        const ls = l[i];
        const head = l[i + 1];
        const rs = l[i + 2];
        if (head.price >= ls.price * 0.99 || head.price >= rs.price * 0.99) continue;
        if (pctDiff(ls.price, rs.price) > 2) continue;
        if (head.idx - ls.idx < 5 || rs.idx - head.idx < 5) continue;
        if (rs.idx - ls.idx > candles.length * 0.6) continue;
        let neck1 = -Infinity, neck2 = -Infinity;
        for (let j = ls.idx + 1; j < head.idx; j++) {
          if (candles[j].high > neck1) neck1 = candles[j].high;
        }
        for (let j = head.idx + 1; j < rs.idx; j++) {
          if (candles[j].high > neck2) neck2 = candles[j].high;
        }
        const neckline = (neck1 + neck2) / 2;
        const height = neckline - head.price;
        if (height / neckline * 100 < 3) continue;
        const confirmed = price > neckline;
        const target = neckline + height;
        results.push({
          name: "HCH Invertido",
          nameEn: "Inverse Head & Shoulders",
          type: "reversal",
          bias: "bullish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 85 : 65,
          entry: neckline,
          stop: head.price,
          target,
          neckline,
          lines: [
            { points: [
              { time: ls.time, value: ls.price },
              { time: head.time, value: head.price },
              { time: rs.time, value: rs.price }
            ], color: "#10b981", lineWidth: 2 },
            { points: [
              { time: ls.time, value: neckline },
              { time: rs.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: {
            points: [
              { time: rs.time, value: neckline },
              { time: candles[Math.min(rs.idx + 15, n - 1)].time, value: target }
            ],
            color: "#10b98180",
            lineWidth: 2,
            style: "dotted"
          },
          description: `Cabeza: $${head.price.toFixed(2)}. Hombros: ~$${((ls.price + rs.price) / 2).toFixed(2)}`
        });
      }
    }
    return results;
  }
  function detectRectangle(candles, pivots) {
    if (pivots.highs.length < 2 || pivots.lows.length < 2) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    const ph = pivots.highs.slice(-3);
    const pl = pivots.lows.slice(-3);
    const highsFlat = ph.length >= 2 && pctDiff(ph[ph.length - 1].price, ph[ph.length - 2].price) < 0.5;
    const lowsFlat = pl.length >= 2 && pctDiff(pl[pl.length - 1].price, pl[pl.length - 2].price) < 0.5;
    if (!highsFlat || !lowsFlat) return null;
    const resistance = (ph[ph.length - 1].price + ph[ph.length - 2].price) / 2;
    const support = (pl[pl.length - 1].price + pl[pl.length - 2].price) / 2;
    const height = resistance - support;
    if (height / support * 100 < 0.5) return null;
    const breakUp = price > resistance;
    const breakDown = price < support;
    if (breakUp) {
      return {
        name: "Rect\xE1ngulo \u2192 Ruptura Alcista",
        nameEn: "Rectangle Breakout Up",
        type: "continuation",
        bias: "bullish",
        status: "confirmed",
        confidence: 70,
        entry: resistance,
        stop: support,
        target: resistance + height,
        lines: [
          { points: ph.slice(-2).map((p) => ({ time: p.time, value: resistance })), color: "#f472b6", lineWidth: 1, style: "dashed" },
          { points: pl.slice(-2).map((p) => ({ time: p.time, value: support })), color: "#22d3ee", lineWidth: 1, style: "dashed" }
        ],
        projectionLine: {
          points: [
            { time: candles[n - 1].time, value: resistance },
            { time: candles[n - 1].time, value: resistance + height }
          ],
          color: "#10b98160",
          lineWidth: 2,
          style: "dotted"
        },
        description: `Rango $${support.toFixed(2)}\u2013$${resistance.toFixed(2)} roto al alza. Target: $${(resistance + height).toFixed(2)}`
      };
    }
    if (breakDown) {
      return {
        name: "Rect\xE1ngulo \u2192 Ruptura Bajista",
        nameEn: "Rectangle Breakout Down",
        type: "continuation",
        bias: "bearish",
        status: "confirmed",
        confidence: 70,
        entry: support,
        stop: resistance,
        target: support - height,
        lines: [
          { points: ph.slice(-2).map((p) => ({ time: p.time, value: resistance })), color: "#f472b6", lineWidth: 1, style: "dashed" },
          { points: pl.slice(-2).map((p) => ({ time: p.time, value: support })), color: "#22d3ee", lineWidth: 1, style: "dashed" }
        ],
        projectionLine: {
          points: [
            { time: candles[n - 1].time, value: support },
            { time: candles[n - 1].time, value: support - height }
          ],
          color: "#ef444460",
          lineWidth: 2,
          style: "dotted"
        },
        description: `Rango $${support.toFixed(2)}\u2013$${resistance.toFixed(2)} roto a la baja. Target: $${(support - height).toFixed(2)}`
      };
    }
    return {
      name: "Rango Lateral",
      nameEn: "Rectangle",
      type: "continuation",
      bias: "bullish",
      // neutral
      status: "forming",
      confidence: 40,
      entry: resistance,
      stop: support,
      target: resistance + height,
      lines: [
        { points: [
          { time: ph[ph.length - 2].time, value: resistance },
          { time: candles[n - 1].time, value: resistance }
        ], color: "#f472b680", lineWidth: 1, style: "dashed" },
        { points: [
          { time: pl[pl.length - 2].time, value: support },
          { time: candles[n - 1].time, value: support }
        ], color: "#22d3ee80", lineWidth: 1, style: "dashed" }
      ],
      description: `Consolidaci\xF3n entre $${support.toFixed(2)} y $${resistance.toFixed(2)}. Esperar ruptura.`
    };
  }
  function detectChannel(candles, pivots) {
    if (pivots.highs.length < 3 || pivots.lows.length < 3) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    const ph = pivots.highs;
    const pl = pivots.lows;
    const recentHighs = ph.slice(-4);
    const recentLows = pl.slice(-4);
    if (recentHighs.length < 3 || recentLows.length < 3) return null;
    const hSlope = (recentHighs[recentHighs.length - 1].price - recentHighs[0].price) / Math.max(1, recentHighs[recentHighs.length - 1].idx - recentHighs[0].idx);
    const lSlope = (recentLows[recentLows.length - 1].price - recentLows[0].price) / Math.max(1, recentLows[recentLows.length - 1].idx - recentLows[0].idx);
    const hSlopePct = hSlope / price * 100;
    const lSlopePct = lSlope / price * 100;
    const avgSlopePct = (Math.abs(hSlopePct) + Math.abs(lSlopePct)) / 2;
    if (avgSlopePct < 0.01) return null;
    const slopeDiff = Math.abs(hSlope - lSlope);
    const avgSlope = (Math.abs(hSlope) + Math.abs(lSlope)) / 2;
    if (avgSlope > 0 && slopeDiff / avgSlope > 1.5) return null;
    const widths = [];
    for (let i = 0; i < Math.min(recentHighs.length, recentLows.length); i++) {
      const h = recentHighs[Math.min(i, recentHighs.length - 1)];
      const l = recentLows[Math.min(i, recentLows.length - 1)];
      widths.push(h.price - l.price);
    }
    const avgWidth = widths.reduce((a, b) => a + b, 0) / widths.length;
    const widthVariance = widths.reduce((a, w) => a + Math.abs(w - avgWidth), 0) / widths.length;
    if (avgWidth > 0 && widthVariance / avgWidth > 0.5) return null;
    if (hSlope < 0 && lSlope < 0) {
      const breakoutLevel = recentHighs[recentHighs.length - 1].price;
      const target = breakoutLevel + avgWidth;
      return {
        name: "Canal Descendente",
        nameEn: "Descending Channel",
        type: "reversal",
        bias: "bullish",
        status: price > breakoutLevel ? "confirmed" : "forming",
        confidence: price > breakoutLevel ? 70 : 50,
        entry: breakoutLevel,
        stop: recentLows[recentLows.length - 1].price,
        target,
        lines: [
          // Upper channel line
          {
            points: recentHighs.map((p) => ({ time: p.time, value: p.price })),
            color: "#f472b6",
            lineWidth: 2
          },
          // Lower channel line
          {
            points: recentLows.map((p) => ({ time: p.time, value: p.price })),
            color: "#22d3ee",
            lineWidth: 2
          }
        ],
        projectionLine: price > breakoutLevel ? {
          points: [
            { time: candles[recentHighs[recentHighs.length - 1].idx]?.time ?? candles[n - 1].time, value: breakoutLevel },
            { time: candles[n - 1].time, value: target }
          ],
          color: "#10b98160",
          lineWidth: 2,
          style: "dotted"
        } : void 0,
        description: `Canal bajista con ${recentHighs.length} techos descendentes. Ruptura alcista por encima de $${breakoutLevel.toFixed(2)}`
      };
    }
    if (hSlope > 0 && lSlope > 0) {
      const breakoutLevel = recentLows[recentLows.length - 1].price;
      const target = breakoutLevel - avgWidth;
      return {
        name: "Canal Ascendente",
        nameEn: "Ascending Channel",
        type: "continuation",
        bias: "bearish",
        status: price < breakoutLevel ? "confirmed" : "forming",
        confidence: price < breakoutLevel ? 70 : 45,
        entry: breakoutLevel,
        stop: recentHighs[recentHighs.length - 1].price,
        target,
        lines: [
          {
            points: recentHighs.map((p) => ({ time: p.time, value: p.price })),
            color: "#f472b6",
            lineWidth: 2
          },
          {
            points: recentLows.map((p) => ({ time: p.time, value: p.price })),
            color: "#22d3ee",
            lineWidth: 2
          }
        ],
        description: `Canal alcista con ${recentLows.length} pisos ascendentes. Quiebre bajista por debajo de $${breakoutLevel.toFixed(2)}`
      };
    }
    return null;
  }
  function detectTripleBottomTop(candles, pivots) {
    const n = candles.length;
    const price = candles[n - 1].close;
    const results = [];
    if (pivots.lows.length >= 3) {
      for (let i = 0; i < pivots.lows.length - 2; i++) {
        const b1 = pivots.lows[i];
        const b2 = pivots.lows[i + 1];
        const b3 = pivots.lows[i + 2];
        const avgPrice = (b1.price + b2.price + b3.price) / 3;
        const maxDiff = Math.max(
          pctDiff(b1.price, avgPrice),
          pctDiff(b2.price, avgPrice),
          pctDiff(b3.price, avgPrice)
        );
        if (maxDiff > 1.5) continue;
        if (b2.idx - b1.idx < 4 || b3.idx - b2.idx < 4) continue;
        let peak = -Infinity;
        for (let j = b1.idx; j <= b3.idx; j++) {
          if (candles[j].high > peak) peak = candles[j].high;
        }
        const neckline = peak;
        const height = neckline - avgPrice;
        if (height / neckline * 100 < 1) continue;
        const confirmed = price > neckline;
        results.push({
          name: "Triple Piso",
          nameEn: "Triple Bottom",
          type: "reversal",
          bias: "bullish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 85 : 65,
          entry: neckline,
          stop: Math.min(b1.price, b2.price, b3.price),
          target: neckline + height,
          neckline,
          lines: [
            { points: [
              { time: b1.time, value: b1.price },
              { time: b2.time, value: b2.price },
              { time: b3.time, value: b3.price }
            ], color: "#10b981", lineWidth: 2 },
            { points: [
              { time: b1.time, value: neckline },
              { time: b3.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: confirmed ? {
            points: [
              { time: b3.time, value: neckline },
              { time: candles[Math.min(b3.idx + 20, n - 1)].time, value: neckline + height }
            ],
            color: "#10b98160",
            lineWidth: 2,
            style: "dotted"
          } : void 0,
          description: `3 pisos en ~$${avgPrice.toFixed(2)}. Neckline: $${neckline.toFixed(2)}`
        });
      }
    }
    if (pivots.highs.length >= 3) {
      for (let i = 0; i < pivots.highs.length - 2; i++) {
        const t1 = pivots.highs[i];
        const t2 = pivots.highs[i + 1];
        const t3 = pivots.highs[i + 2];
        const avgPrice = (t1.price + t2.price + t3.price) / 3;
        const maxDiff = Math.max(
          pctDiff(t1.price, avgPrice),
          pctDiff(t2.price, avgPrice),
          pctDiff(t3.price, avgPrice)
        );
        if (maxDiff > 1.5) continue;
        if (t2.idx - t1.idx < 4 || t3.idx - t2.idx < 4) continue;
        let valley = Infinity;
        for (let j = t1.idx; j <= t3.idx; j++) {
          if (candles[j].low < valley) valley = candles[j].low;
        }
        const neckline = valley;
        const height = avgPrice - neckline;
        if (height / neckline * 100 < 1) continue;
        const confirmed = price < neckline;
        results.push({
          name: "Triple Techo",
          nameEn: "Triple Top",
          type: "reversal",
          bias: "bearish",
          status: confirmed ? "confirmed" : "forming",
          confidence: confirmed ? 85 : 65,
          entry: neckline,
          stop: Math.max(t1.price, t2.price, t3.price),
          target: neckline - height,
          neckline,
          lines: [
            { points: [
              { time: t1.time, value: t1.price },
              { time: t2.time, value: t2.price },
              { time: t3.time, value: t3.price }
            ], color: "#ef4444", lineWidth: 2 },
            { points: [
              { time: t1.time, value: neckline },
              { time: t3.time, value: neckline }
            ], color: "#f59e0b", lineWidth: 1, style: "dashed" }
          ],
          projectionLine: confirmed ? {
            points: [
              { time: t3.time, value: neckline },
              { time: candles[Math.min(t3.idx + 20, n - 1)].time, value: neckline - height }
            ],
            color: "#ef444460",
            lineWidth: 2,
            style: "dotted"
          } : void 0,
          description: `3 techos en ~$${avgPrice.toFixed(2)}. Neckline: $${neckline.toFixed(2)}`
        });
      }
    }
    return results;
  }
  function detectPennant(candles, pivots) {
    if (candles.length < 25) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    for (let poleEnd = n - 6; poleEnd >= n - 20 && poleEnd >= 8; poleEnd--) {
      for (let poleStart = poleEnd - 4; poleStart >= Math.max(0, poleEnd - 12); poleStart--) {
        const poleH = candles[poleEnd].high - candles[poleStart].low;
        const polePct = poleH / candles[poleStart].low * 100;
        if (polePct < 2.5 || poleEnd - poleStart < 3) continue;
        const pennantCandles = candles.slice(poleEnd, n);
        if (pennantCandles.length < 4) continue;
        const pHighs = pennantCandles.filter((_, i) => i > 0).map((c, i) => ({ idx: i, h: c.high }));
        const pLows = pennantCandles.filter((_, i) => i > 0).map((c, i) => ({ idx: i, l: c.low }));
        const firstH = Math.max(...pennantCandles.slice(0, 2).map((c) => c.high));
        const lastH = Math.max(...pennantCandles.slice(-2).map((c) => c.high));
        const firstL = Math.min(...pennantCandles.slice(0, 2).map((c) => c.low));
        const lastL = Math.min(...pennantCandles.slice(-2).map((c) => c.low));
        const highsConverging = lastH < firstH;
        const lowsConverging = lastL > firstL;
        if (!highsConverging || !lowsConverging) continue;
        const rangeFirst = firstH - firstL;
        const rangeLast = lastH - lastL;
        if (rangeLast > rangeFirst * 0.8) continue;
        const breakoutLevel = lastH;
        const target = breakoutLevel + poleH;
        return {
          name: "Bander\xEDn Alcista",
          nameEn: "Pennant",
          type: "continuation",
          bias: "bullish",
          status: price > breakoutLevel ? "confirmed" : "forming",
          confidence: price > breakoutLevel ? 75 : 55,
          entry: breakoutLevel,
          stop: lastL,
          target,
          lines: [
            // Pole
            { points: [
              { time: candles[poleStart].time, value: candles[poleStart].low },
              { time: candles[poleEnd].time, value: candles[poleEnd].high }
            ], color: "#10b981", lineWidth: 2 },
            // Pennant upper
            { points: [
              { time: pennantCandles[0].time, value: firstH },
              { time: pennantCandles[pennantCandles.length - 1].time, value: lastH }
            ], color: "#a78bfa", lineWidth: 1 },
            // Pennant lower
            { points: [
              { time: pennantCandles[0].time, value: firstL },
              { time: pennantCandles[pennantCandles.length - 1].time, value: lastL }
            ], color: "#a78bfa", lineWidth: 1 }
          ],
          projectionLine: {
            points: [
              { time: pennantCandles[pennantCandles.length - 1].time, value: breakoutLevel },
              { time: pennantCandles[pennantCandles.length - 1].time, value: target }
            ],
            color: "#10b98160",
            lineWidth: 2,
            style: "dotted"
          },
          description: `Asta: ${polePct.toFixed(1)}%. Consolidaci\xF3n triangular. Target: $${target.toFixed(2)}`
        };
      }
    }
    return null;
  }
  function detectRoundingBottom(candles, pivots) {
    if (candles.length < 30) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    const third = Math.floor(n / 3);
    if (third < 8) return null;
    const seg1 = candles.slice(0, third);
    const seg2 = candles.slice(third, third * 2);
    const seg3 = candles.slice(third * 2);
    const avg1 = seg1.reduce((s, c) => s + c.close, 0) / seg1.length;
    const avg2 = seg2.reduce((s, c) => s + c.close, 0) / seg2.length;
    const avg3 = seg3.reduce((s, c) => s + c.close, 0) / seg3.length;
    if (avg1 <= avg2 || avg3 <= avg2) return null;
    if (avg2 >= avg1 * 0.97) return null;
    const resistance = Math.max(candles[0].high, candles[n - 1].high);
    const bottom = Math.min(...seg2.map((c) => c.low));
    const height = resistance - bottom;
    if (height / resistance * 100 < 2) return null;
    const confirmed = price > resistance;
    const curvePoints = [0, third / 2, third, third * 1.5, third * 2, n - 1].map((idx) => {
      const i = Math.min(Math.floor(idx), n - 1);
      return { time: candles[i].time, value: candles[i].close };
    });
    return {
      name: "Piso Redondeado",
      nameEn: "Rounding Bottom",
      type: "reversal",
      bias: "bullish",
      status: confirmed ? "confirmed" : "forming",
      confidence: confirmed ? 75 : 50,
      entry: resistance,
      stop: bottom,
      target: resistance + height,
      lines: [
        { points: curvePoints, color: "#10b981", lineWidth: 2 },
        // Resistance line
        { points: [
          { time: candles[0].time, value: resistance },
          { time: candles[n - 1].time, value: resistance }
        ], color: "#f472b6", lineWidth: 1, style: "dashed" }
      ],
      projectionLine: confirmed ? {
        points: [
          { time: candles[n - 1].time, value: resistance },
          { time: candles[n - 1].time, value: resistance + height }
        ],
        color: "#10b98160",
        lineWidth: 2,
        style: "dotted"
      } : void 0,
      description: `Piso en $${bottom.toFixed(2)}, resistencia en $${resistance.toFixed(2)}`
    };
  }
  function detectDiamond(candles, pivots) {
    if (pivots.highs.length < 4 || pivots.lows.length < 4) return null;
    const n = candles.length;
    const price = candles[n - 1].close;
    const mid = Math.floor(pivots.highs.length / 2);
    const firstHalf = pivots.highs.slice(0, mid);
    const secondHalf = pivots.highs.slice(mid);
    if (firstHalf.length < 2 || secondHalf.length < 2) return null;
    const fhExpanding = firstHalf[firstHalf.length - 1].price > firstHalf[0].price;
    const shContracting = secondHalf[secondHalf.length - 1].price < secondHalf[0].price;
    if (!fhExpanding || !shContracting) return null;
    const midL = Math.floor(pivots.lows.length / 2);
    const firstLows = pivots.lows.slice(0, midL);
    const secondLows = pivots.lows.slice(midL);
    if (firstLows.length < 2 || secondLows.length < 2) return null;
    const flExpanding = firstLows[firstLows.length - 1].price < firstLows[0].price;
    const slContracting = secondLows[secondLows.length - 1].price > secondLows[0].price;
    if (!flExpanding || !slContracting) return null;
    const allPrices = [...pivots.highs, ...pivots.lows].map((p) => p.price);
    const highest = Math.max(...allPrices);
    const lowest = Math.min(...allPrices);
    const height = highest - lowest;
    if (height / lowest * 100 < 2) return null;
    const breakoutDown = price < secondLows[secondLows.length - 1].price;
    const target = breakoutDown ? lowest - height : highest + height;
    return {
      name: "Diamante",
      nameEn: "Diamond",
      type: "reversal",
      bias: "bearish",
      status: breakoutDown ? "confirmed" : "forming",
      confidence: breakoutDown ? 70 : 45,
      entry: secondLows[secondLows.length - 1].price,
      stop: highest,
      target,
      lines: [
        // Upper diamond outline
        { points: [
          { time: firstHalf[0].time, value: firstHalf[0].price },
          { time: firstHalf[firstHalf.length - 1].time, value: firstHalf[firstHalf.length - 1].price },
          { time: secondHalf[secondHalf.length - 1].time, value: secondHalf[secondHalf.length - 1].price }
        ], color: "#f472b6", lineWidth: 2 },
        // Lower diamond outline
        { points: [
          { time: firstLows[0].time, value: firstLows[0].price },
          { time: firstLows[firstLows.length - 1].time, value: firstLows[firstLows.length - 1].price },
          { time: secondLows[secondLows.length - 1].time, value: secondLows[secondLows.length - 1].price }
        ], color: "#22d3ee", lineWidth: 2 }
      ],
      description: `Expansi\xF3n \u2192 contracci\xF3n. Alto $${highest.toFixed(2)}, bajo $${lowest.toFixed(2)}`
    };
  }
  function fibRatio(move, reference) {
    return reference !== 0 ? Math.abs(move / reference) : 0;
  }
  function nearFib(ratio, target, tolerance = 0.05) {
    return Math.abs(ratio - target) <= tolerance;
  }
  function detectHarmonics(candles, pivots) {
    const results = [];
    const n = candles.length;
    const price = candles[n - 1].close;
    const allPivots = [
      ...pivots.highs.map((p) => ({ ...p, type: "H" })),
      ...pivots.lows.map((p) => ({ ...p, type: "L" }))
    ].sort((a, b) => a.idx - b.idx);
    if (allPivots.length < 4) return results;
    const recent = allPivots.slice(-8);
    for (let i = 0; i <= recent.length - 4; i++) {
      const A = recent[i];
      const B = recent[i + 1];
      const C = recent[i + 2];
      const D = recent[i + 3];
      if (A.type === B.type || B.type === C.type || C.type === D.type) continue;
      const AB = B.price - A.price;
      const BC = C.price - B.price;
      const CD = D.price - C.price;
      if (Math.sign(AB) === Math.sign(BC)) continue;
      if (Math.sign(AB) !== Math.sign(CD)) continue;
      const bcRatio = fibRatio(BC, AB);
      const cdRatio = fibRatio(CD, BC);
      if (nearFib(bcRatio, 0.618, 0.08) && nearFib(cdRatio, 1.272, 0.1)) {
        const isBullish2 = D.type === "L";
        results.push({
          name: "ABCD",
          nameEn: "ABCD",
          type: "reversal",
          bias: isBullish2 ? "bullish" : "bearish",
          status: "confirmed",
          confidence: 70,
          entry: D.price,
          stop: isBullish2 ? D.price - Math.abs(CD) * 0.3 : D.price + Math.abs(CD) * 0.3,
          target: isBullish2 ? D.price + Math.abs(AB) * 0.618 : D.price - Math.abs(AB) * 0.618,
          lines: [
            { points: [
              { time: A.time, value: A.price },
              { time: B.time, value: B.price },
              { time: C.time, value: C.price },
              { time: D.time, value: D.price }
            ], color: isBullish2 ? "#10b981" : "#ef4444", lineWidth: 2 },
            // AB line dashed for reference
            { points: [
              { time: A.time, value: A.price },
              { time: C.time, value: C.price }
            ], color: "#a78bfa40", lineWidth: 1, style: "dashed" }
          ],
          description: `BC=${(bcRatio * 100).toFixed(0)}% de AB, CD=${(cdRatio * 100).toFixed(0)}% de BC`
        });
      }
    }
    for (let i = 0; i <= recent.length - 5; i++) {
      const X = recent[i];
      const A = recent[i + 1];
      const B = recent[i + 2];
      const C = recent[i + 3];
      const D = recent[i + 4];
      if (X.type === A.type || A.type === B.type || B.type === C.type || C.type === D.type) continue;
      const XA = A.price - X.price;
      const AB = B.price - A.price;
      const BC = C.price - B.price;
      const CD = D.price - C.price;
      if (Math.sign(XA) === Math.sign(AB)) continue;
      const abRatio = fibRatio(AB, XA);
      const bcRatio = fibRatio(BC, AB);
      const xdRatio = fibRatio(D.price - X.price, XA);
      if (nearFib(abRatio, 0.618, 0.08) && nearFib(xdRatio, 0.786, 0.08)) {
        const isBullish2 = D.type === "L";
        results.push({
          name: "Gartley",
          nameEn: "Gartley",
          type: "reversal",
          bias: isBullish2 ? "bullish" : "bearish",
          status: "confirmed",
          confidence: 75,
          entry: D.price,
          stop: X.price,
          target: isBullish2 ? D.price + Math.abs(XA) * 0.618 : D.price - Math.abs(XA) * 0.618,
          lines: [
            { points: [
              { time: X.time, value: X.price },
              { time: A.time, value: A.price },
              { time: B.time, value: B.price },
              { time: C.time, value: C.price },
              { time: D.time, value: D.price }
            ], color: isBullish2 ? "#00e5ff" : "#ff6e40", lineWidth: 2 },
            // XA reference
            { points: [
              { time: X.time, value: X.price },
              { time: D.time, value: D.price }
            ], color: "#a78bfa40", lineWidth: 1, style: "dashed" }
          ],
          description: `AB=${(abRatio * 100).toFixed(0)}% XA. D en ${(xdRatio * 100).toFixed(0)}% de XA (ideal: 78.6%)`
        });
        continue;
      }
      if (nearFib(abRatio, 0.786, 0.08) && (nearFib(xdRatio, 1.272, 0.1) || nearFib(xdRatio, 1.618, 0.1))) {
        const isBullish2 = D.type === "L";
        results.push({
          name: "Butterfly",
          nameEn: "Butterfly",
          type: "reversal",
          bias: isBullish2 ? "bullish" : "bearish",
          status: "confirmed",
          confidence: 70,
          entry: D.price,
          stop: isBullish2 ? D.price - Math.abs(XA) * 0.2 : D.price + Math.abs(XA) * 0.2,
          target: isBullish2 ? D.price + Math.abs(XA) * 0.618 : D.price - Math.abs(XA) * 0.618,
          lines: [
            { points: [
              { time: X.time, value: X.price },
              { time: A.time, value: A.price },
              { time: B.time, value: B.price },
              { time: C.time, value: C.price },
              { time: D.time, value: D.price }
            ], color: isBullish2 ? "#76ff03" : "#f50057", lineWidth: 2 },
            { points: [
              { time: X.time, value: X.price },
              { time: D.time, value: D.price }
            ], color: "#a78bfa40", lineWidth: 1, style: "dashed" }
          ],
          description: `AB=${(abRatio * 100).toFixed(0)}% XA. D en ${(xdRatio * 100).toFixed(0)}% de XA (ideal: 127-162%)`
        });
      }
    }
    return results;
  }
  function detectChartPatterns(candles) {
    if (candles.length < 25) return [];
    const pivots = findPivots(candles, 3);
    const patterns = [];
    patterns.push(...detectHeadShoulders(candles, pivots));
    patterns.push(...detectDoubleTopBottom(candles, pivots));
    patterns.push(...detectTripleBottomTop(candles, pivots));
    const channel = detectChannel(candles, pivots);
    if (channel) patterns.push(channel);
    const flag = detectFlag(candles, pivots);
    if (flag) patterns.push(flag);
    const pennant = detectPennant(candles, pivots);
    if (pennant) patterns.push(pennant);
    patterns.push(...detectWedge(candles, pivots));
    const rounding = detectRoundingBottom(candles, pivots);
    if (rounding) patterns.push(rounding);
    const diamond = detectDiamond(candles, pivots);
    if (diamond) patterns.push(diamond);
    patterns.push(...detectHarmonics(candles, pivots));
    const rect = detectRectangle(candles, pivots);
    if (rect && patterns.length < 3) patterns.push(rect);
    const unique = dedupePatterns(patterns);
    return unique.slice(0, 8);
  }
  function timeToNum(t) {
    return typeof t === "number" ? t : Date.parse(t);
  }
  function dedupePatterns(patterns) {
    const seen = /* @__PURE__ */ new Set();
    const out = [];
    for (const p of [...patterns].sort((a, b) => b.confidence - a.confidence)) {
      const times = p.lines.flatMap((l) => l.points.map((pt) => timeToNum(pt.time)));
      const key = times.length >= 2 ? `${p.nameEn}|${p.bias}|${Math.min(...times)}|${Math.max(...times)}` : `${p.nameEn}|${p.bias}|${p.description}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(p);
    }
    return out;
  }

  // portal/lib/candlePatterns.ts
  function body(c) {
    return Math.abs(c.close - c.open);
  }
  function upperWick(c) {
    return c.high - Math.max(c.open, c.close);
  }
  function lowerWick(c) {
    return Math.min(c.open, c.close) - c.low;
  }
  function range(c) {
    return c.high - c.low;
  }
  function isBullish(c) {
    return c.close > c.open;
  }
  function isBearish(c) {
    return c.close < c.open;
  }
  function midpoint(c) {
    return (c.open + c.close) / 2;
  }
  function detectMarubozu(c, avgBody) {
    const b = body(c);
    const uw = upperWick(c);
    const lw = lowerWick(c);
    const r = range(c);
    if (r < 1e-12) return null;
    if (b / r >= 0.9 && b > avgBody * 1.5) {
      return {
        idx: 0,
        time: c.time,
        name: isBullish(c) ? "Marubozu Alcista" : "Marubozu Bajista",
        nameEn: "Marubozu",
        bias: isBullish(c) ? "bullish" : "bearish",
        description: `Vela fuerte sin mechas: impulso ${isBullish(c) ? "comprador" : "vendedor"} decisivo`,
        strength: 3
      };
    }
    return null;
  }
  function detectHammer(c, avgBody) {
    const b = body(c);
    const lw = lowerWick(c);
    const uw = upperWick(c);
    if (b < 1e-12) return null;
    if (lw >= b * 2 && uw <= b * 0.3) {
      return {
        idx: 0,
        time: c.time,
        name: "Martillo",
        nameEn: "Hammer",
        bias: "bullish",
        description: "Mecha inferior larga: los vendedores empujaron pero los compradores recuperaron",
        strength: 2
      };
    }
    return null;
  }
  function detectShootingStar(c, avgBody) {
    const b = body(c);
    const uw = upperWick(c);
    const lw = lowerWick(c);
    if (b < 1e-12) return null;
    if (uw >= b * 2 && lw <= b * 0.3) {
      return {
        idx: 0,
        time: c.time,
        name: "Estrella Fugaz",
        nameEn: "Shooting Star",
        bias: "bearish",
        description: "Mecha superior larga: los compradores empujaron pero los vendedores rechazaron",
        strength: 2
      };
    }
    return null;
  }
  function detectDoji(c, avgBody) {
    const b = body(c);
    const r = range(c);
    if (r < 1e-12) return null;
    if (b / r <= 0.1 && r > avgBody * 0.5) {
      return {
        idx: 0,
        time: c.time,
        name: "Doji",
        nameEn: "Doji",
        bias: "bullish",
        // neutral realmente, pero depende del contexto
        description: "Indecisi\xF3n: apertura \u2248 cierre. Posible cambio de tendencia",
        strength: 1
      };
    }
    return null;
  }
  function detectEngulfing(prev, curr) {
    const prevBody = body(prev);
    const currBody = body(curr);
    if (prevBody < 1e-12) return null;
    if (isBearish(prev) && isBullish(curr) && curr.open <= prev.close && curr.close >= prev.open && currBody > prevBody) {
      return {
        idx: 0,
        time: curr.time,
        name: "Envolvente Alcista",
        nameEn: "Bullish Engulfing",
        bias: "bullish",
        description: "La vela verde envuelve completamente a la roja anterior: reversi\xF3n alcista",
        strength: 3
      };
    }
    if (isBullish(prev) && isBearish(curr) && curr.open >= prev.close && curr.close <= prev.open && currBody > prevBody) {
      return {
        idx: 0,
        time: curr.time,
        name: "Envolvente Bajista",
        nameEn: "Bearish Engulfing",
        bias: "bearish",
        description: "La vela roja envuelve completamente a la verde anterior: reversi\xF3n bajista",
        strength: 3
      };
    }
    return null;
  }
  function detectDarkCloud(prev, curr) {
    if (!isBullish(prev) || !isBearish(curr)) return null;
    if (curr.open > prev.close && curr.close < midpoint(prev) && curr.close > prev.open) {
      return {
        idx: 0,
        time: curr.time,
        name: "Nube Oscura",
        nameEn: "Dark Cloud Cover",
        bias: "bearish",
        description: "Abre por encima del cierre anterior y penetra el 50% del cuerpo: presi\xF3n vendedora",
        strength: 2
      };
    }
    return null;
  }
  function detectHarami(prev, curr) {
    const prevBody = body(prev);
    const currBody = body(curr);
    if (prevBody < 1e-12 || currBody >= prevBody) return null;
    const prevHigh = Math.max(prev.open, prev.close);
    const prevLow = Math.min(prev.open, prev.close);
    const currHigh = Math.max(curr.open, curr.close);
    const currLow = Math.min(curr.open, curr.close);
    if (currHigh <= prevHigh && currLow >= prevLow && currBody < prevBody * 0.5) {
      const bias = isBearish(prev) ? "bullish" : "bearish";
      return {
        idx: 0,
        time: curr.time,
        name: `Harami ${bias === "bullish" ? "Alcista" : "Bajista"}`,
        nameEn: "Harami",
        bias,
        description: `Vela peque\xF1a contenida en la anterior: p\xE9rdida de momentum ${isBearish(prev) ? "vendedor" : "comprador"}`,
        strength: 2
      };
    }
    return null;
  }
  function detectCandlePatterns(candles, lookback = 30) {
    if (candles.length < 10) return [];
    const bodies = candles.slice(-50).map((c) => body(c));
    const avgBody = bodies.reduce((s, b) => s + b, 0) / bodies.length;
    const patterns = [];
    const start = Math.max(1, candles.length - lookback);
    for (let i = start; i < candles.length; i++) {
      const curr = candles[i];
      const prev = candles[i - 1];
      for (const detect of [detectMarubozu, detectHammer, detectShootingStar, detectDoji]) {
        const p = detect(curr, avgBody);
        if (p) {
          p.idx = i;
          patterns.push(p);
          break;
        }
      }
      for (const detect of [detectEngulfing, detectDarkCloud, detectHarami]) {
        const p = detect(prev, curr);
        if (p) {
          p.idx = i;
          patterns.push(p);
          break;
        }
      }
    }
    return patterns;
  }

  // portal/lib/patterns.ts
  function detectLevels(candles, lookback = 5, tolerancePct = 5e-3, minTouches = 2, maxLevels = 8) {
    const n = candles.length;
    if (n < lookback * 2 + 1) return [];
    const pivots = [];
    for (let i = lookback; i < n - lookback; i++) {
      const h = candles[i].high;
      const l = candles[i].low;
      let isHigh = true;
      let isLow = true;
      for (let j = i - lookback; j <= i + lookback; j++) {
        if (j === i) continue;
        if (candles[j].high >= h) isHigh = false;
        if (candles[j].low <= l) isLow = false;
      }
      if (isHigh) pivots.push({ price: h, kind: "resistance", idx: i });
      if (isLow) pivots.push({ price: l, kind: "support", idx: i });
    }
    if (!pivots.length) return [];
    pivots.sort((a, b) => a.price - b.price);
    const lastPrice = candles[n - 1].close;
    const tol = lastPrice * tolerancePct;
    const groups = [];
    let current = [pivots[0]];
    for (let i = 1; i < pivots.length; i++) {
      if (Math.abs(pivots[i].price - current[current.length - 1].price) <= tol) {
        current.push(pivots[i]);
      } else {
        groups.push(current);
        current = [pivots[i]];
      }
    }
    groups.push(current);
    const levels = [];
    for (const group of groups) {
      if (group.length < minTouches) continue;
      const avg = group.reduce((s, p) => s + p.price, 0) / group.length;
      const supportCount = group.filter((p) => p.kind === "support").length;
      const kind = supportCount >= group.length / 2 ? "support" : "resistance";
      const recency = Math.max(...group.map((p) => p.idx)) / n;
      const strength = Math.min(1, group.length / 5 * 0.6 + recency * 0.4);
      levels.push({ price: avg, kind, touches: group.length, strength });
    }
    levels.sort((a, b) => b.strength - a.strength);
    return levels.slice(0, maxLevels);
  }
  function detectFVG(candles, minGapPct = 2e-3) {
    if (candles.length < 5) return [];
    const fvgs = [];
    const lastClose = candles[candles.length - 1].close;
    for (let i = 1; i < candles.length - 1; i++) {
      const prev = candles[i - 1];
      const curr = candles[i];
      const next = candles[i + 1];
      if (next.low > prev.high && (next.low - prev.high) / prev.high >= minGapPct) {
        fvgs.push({
          kind: "bullish",
          top: next.low,
          bottom: prev.high,
          startTime: prev.time,
          endTime: next.time,
          filled: lastClose < next.low
        });
      }
      if (next.high < prev.low && (prev.low - next.high) / prev.low >= minGapPct) {
        fvgs.push({
          kind: "bearish",
          top: prev.low,
          bottom: next.high,
          startTime: prev.time,
          endTime: next.time,
          filled: lastClose > next.high
        });
      }
    }
    const unfilled = fvgs.filter((f2) => !f2.filled);
    return unfilled.slice(-10);
  }
  function detectRejections(candles, levels, minWickRatio = 2, proximityPct = 5e-3) {
    if (candles.length < 3 || !levels.length) return [];
    const rejections = [];
    const start = Math.max(1, candles.length - 20);
    for (let i = start; i < candles.length; i++) {
      const { open: o, high: h, low: l, close: c, time } = candles[i];
      const body2 = Math.abs(c - o) || l * 1e-4;
      const upperWick2 = h - Math.max(o, c);
      const lowerWick2 = Math.min(o, c) - l;
      for (const level of levels) {
        const proximity = level.price * proximityPct;
        if (level.kind === "support" && Math.abs(l - level.price) <= proximity && lowerWick2 / body2 >= minWickRatio) {
          rejections.push({ idx: i, time, kind: "bullish", price: c, wickRatio: lowerWick2 / body2, nearLevel: level.price });
          break;
        }
        if (level.kind === "resistance" && Math.abs(h - level.price) <= proximity && upperWick2 / body2 >= minWickRatio) {
          rejections.push({ idx: i, time, kind: "bearish", price: c, wickRatio: upperWick2 / body2, nearLevel: level.price });
          break;
        }
      }
    }
    return rejections;
  }
  function computeVolumeProfile(candles, numBins = 24) {
    if (candles.length < 5) return [];
    const priceLow = Math.min(...candles.map((c) => c.low));
    const priceHigh = Math.max(...candles.map((c) => c.high));
    if (priceHigh <= priceLow) return [];
    const binSize = (priceHigh - priceLow) / numBins;
    const bins = new Array(numBins).fill(0);
    for (const c of candles) {
      const lo = Math.max(0, Math.floor((c.low - priceLow) / binSize));
      const hi = Math.min(numBins - 1, Math.floor((c.high - priceLow) / binSize));
      const nBins = hi - lo + 1;
      if (nBins > 0) {
        const perBin = (c.volume ?? 0) / nBins;
        for (let b = lo; b <= hi; b++) bins[b] += perBin;
      }
    }
    const total = bins.reduce((s, v) => s + v, 0);
    if (total <= 0) return [];
    const pocIdx = bins.indexOf(Math.max(...bins));
    return bins.map((vol, i) => ({
      priceLevel: priceLow + (i + 0.5) * binSize,
      volume: vol,
      pct: vol / total * 100,
      isPOC: i === pocIdx
    }));
  }

  // portal/lib/utils.ts
  function computeEMA(values, period) {
    const k = 2 / (period + 1);
    const result = [];
    let ema = null;
    for (let i = 0; i < values.length; i++) {
      if (i < period - 1) {
        result.push(null);
        continue;
      }
      if (ema === null) {
        const slice = values.slice(0, period);
        ema = slice.reduce((a, b) => a + b, 0) / period;
      } else {
        ema = values[i] * k + ema * (1 - k);
      }
      result.push(ema);
    }
    return result;
  }

  // portal/lib/analyzer.ts
  function rsi(closes, period = 14) {
    if (closes.length < period + 1) return 50;
    let gains = 0, losses = 0;
    for (let i = closes.length - period; i < closes.length; i++) {
      const diff = closes[i] - closes[i - 1];
      if (diff > 0) gains += diff;
      else losses -= diff;
    }
    if (losses === 0) return 100;
    const rs = gains / period / (losses / period);
    return 100 - 100 / (1 + rs);
  }
  function atr(candles, period = 14) {
    if (candles.length < period + 1) return 0;
    let atrVal = 0;
    const alpha = 1 / period;
    for (let i = 1; i < candles.length; i++) {
      const tr = Math.max(
        candles[i].high - candles[i].low,
        Math.abs(candles[i].high - candles[i - 1].close),
        Math.abs(candles[i].low - candles[i - 1].close)
      );
      atrVal = i <= period ? atrVal + tr / period : atrVal * (1 - alpha) + tr * alpha;
    }
    return atrVal;
  }
  function detectTriangleSimple(candles, lookback = 3) {
    const empty = { pattern: null, pivotHighs: [], pivotLows: [] };
    if (candles.length < 30) return empty;
    const offset = Math.max(0, candles.length - 40);
    const recent = candles.slice(-40);
    const pivotHighs = [];
    const pivotLows = [];
    for (let i = lookback; i < recent.length - lookback; i++) {
      let isHigh = true, isLow = true;
      for (let j = i - lookback; j <= i + lookback; j++) {
        if (j === i) continue;
        if (recent[j].high >= recent[i].high) isHigh = false;
        if (recent[j].low <= recent[i].low) isLow = false;
      }
      if (isHigh) pivotHighs.push({ idx: i, price: recent[i].high });
      if (isLow) pivotLows.push({ idx: i, price: recent[i].low });
    }
    const pivotsH = pivotHighs.map((p) => ({ ...p, idx: p.idx + offset, time: candles[p.idx + offset]?.time ?? 0 }));
    const pivotsL = pivotLows.map((p) => ({ ...p, idx: p.idx + offset, time: candles[p.idx + offset]?.time ?? 0 }));
    if (pivotHighs.length < 2 || pivotLows.length < 2) return { pattern: null, pivotHighs: pivotsH, pivotLows: pivotsL };
    const ph = pivotHighs.slice(-3);
    const pl = pivotLows.slice(-3);
    const highsDescending = ph.length >= 2 && ph[ph.length - 1].price < ph[ph.length - 2].price;
    const lowsAscending = pl.length >= 2 && pl[pl.length - 1].price > pl[pl.length - 2].price;
    const highsFlat = ph.length >= 2 && Math.abs(ph[ph.length - 1].price - ph[ph.length - 2].price) / ph[ph.length - 2].price < 3e-3;
    const lowsFlat = pl.length >= 2 && Math.abs(pl[pl.length - 1].price - pl[pl.length - 2].price) / pl[pl.length - 2].price < 3e-3;
    const lastClose = candles[candles.length - 1].close;
    const lastHigh = ph[ph.length - 1].price;
    const lastLow = pl[pl.length - 1].price;
    if (highsDescending && lowsAscending) {
      const breakoutUp = lastClose > lastHigh;
      return {
        pattern: {
          name: "Tri\xE1ngulo Sim\xE9trico",
          description: `M\xE1ximos decrecientes + m\xEDnimos crecientes. Rango comprimido ${((lastHigh - lastLow) / lastLow * 100).toFixed(1)}%.`,
          bias: breakoutUp ? "bullish" : "neutral",
          confirmationRule: `Cierre por encima de ${lastHigh.toFixed(2)} con volumen para confirmar ruptura alcista`,
          confirmed: breakoutUp,
          strength: breakoutUp ? 75 : 50
        },
        pivotHighs: pivotsH,
        pivotLows: pivotsL
      };
    }
    if (highsFlat && lowsAscending) {
      const breakoutUp = lastClose > lastHigh;
      return {
        pattern: {
          name: "Tri\xE1ngulo Ascendente",
          description: `Resistencia plana en ${lastHigh.toFixed(2)} con m\xEDnimos crecientes. Sesgo alcista.`,
          bias: "bullish",
          confirmationRule: `Cierre por encima de ${lastHigh.toFixed(2)} con volumen > promedio`,
          confirmed: breakoutUp,
          strength: breakoutUp ? 80 : 60
        },
        pivotHighs: pivotsH,
        pivotLows: pivotsL
      };
    }
    if (highsDescending && lowsFlat) {
      const breakoutDown = lastClose < lastLow;
      return {
        pattern: {
          name: "Tri\xE1ngulo Descendente",
          description: `Soporte plano en ${lastLow.toFixed(2)} con m\xE1ximos decrecientes. Sesgo bajista.`,
          bias: "bearish",
          confirmationRule: `Cierre por debajo de ${lastLow.toFixed(2)} con volumen para confirmar quiebre`,
          confirmed: breakoutDown,
          strength: breakoutDown ? 80 : 60
        },
        pivotHighs: pivotsH,
        pivotLows: pivotsL
      };
    }
    return { pattern: null, pivotHighs: pivotsH, pivotLows: pivotsL };
  }
  function analyzeMarket(candles, symbol, timeframe) {
    const n = candles.length;
    const price = n > 0 ? candles[n - 1].close : 0;
    const closes = candles.map((c) => c.close);
    const ema9arr = computeEMA(closes, 9);
    const ema21arr = computeEMA(closes, 21);
    const ema50arr = computeEMA(closes, 50);
    const ema200arr = computeEMA(closes, 200);
    const ema9 = ema9arr[n - 1] ?? price;
    const ema21 = ema21arr[n - 1] ?? price;
    const ema50 = ema50arr[n - 1] ?? price;
    const ema200 = ema200arr[n - 1] ?? price;
    const rsiVal = rsi(closes, 14);
    const atrVal = atr(candles, 14);
    const atrPct = price > 0 ? atrVal / price * 100 : 0;
    const recentVol = n >= 20 ? candles.slice(-1)[0].volume ?? 0 : 0;
    const avgVol = n >= 20 ? candles.slice(-21, -1).reduce((s, c) => s + (c.volume ?? 0), 0) / 20 : recentVol || 1;
    const volumeRatio = avgVol > 0 ? recentVol / avgVol : 1;
    const levels = detectLevels(candles, 5, 5e-3, 2, 8);
    const fvgs = detectFVG(candles, 2e-3);
    const rejections = detectRejections(candles, levels, 2, 5e-3);
    const volumeProfile = computeVolumeProfile(candles, 24);
    const poc = volumeProfile.find((b) => b.isPOC);
    const patterns = [];
    const details = [];
    const emaBullish = ema9 > ema21 && ema21 > ema50;
    const emaBearish = ema9 < ema21 && ema21 < ema50;
    const aboveEma200 = price > ema200;
    if (emaBullish && aboveEma200) {
      patterns.push({
        name: "Tendencia alcista",
        description: "EMAs alineadas (9 > 21 > 50) y precio arriba de EMA200",
        bias: "bullish",
        confirmationRule: "Se mantiene mientras EMA9 > EMA21",
        confirmed: true,
        strength: 70
      });
      details.push(`Tendencia alcista: EMAs alineadas, precio ${((price / ema200 - 1) * 100).toFixed(1)}% arriba de EMA200`);
    } else if (emaBearish) {
      patterns.push({
        name: "Tendencia bajista",
        description: "EMAs alineadas a la baja (9 < 21 < 50)",
        bias: "bearish",
        confirmationRule: "Se mantiene mientras EMA9 < EMA21",
        confirmed: true,
        strength: 70
      });
      details.push("Tendencia bajista: EMAs alineadas a la baja");
    } else {
      details.push("Sin tendencia clara: EMAs cruzadas, mercado en rango");
    }
    if (rsiVal < 30) {
      patterns.push({
        name: "RSI Sobreventa",
        description: `RSI(14) = ${rsiVal.toFixed(0)} \u2014 zona de sobreventa`,
        bias: "bullish",
        confirmationRule: "RSI cruza arriba de 30 para confirmar reversi\xF3n",
        confirmed: rsiVal > 25,
        strength: 65
      });
      details.push(`RSI en sobreventa (${rsiVal.toFixed(0)}): posible rebote`);
    } else if (rsiVal > 70) {
      patterns.push({
        name: "RSI Sobrecompra",
        description: `RSI(14) = ${rsiVal.toFixed(0)} \u2014 zona de sobrecompra`,
        bias: "bearish",
        confirmationRule: "RSI cruza abajo de 70 para confirmar correcci\xF3n",
        confirmed: rsiVal < 75,
        strength: 65
      });
      details.push(`RSI en sobrecompra (${rsiVal.toFixed(0)}): posible correcci\xF3n`);
    } else {
      details.push(`RSI neutral (${rsiVal.toFixed(0)})`);
    }
    const triangleResult = detectTriangleSimple(candles);
    if (triangleResult.pattern) {
      patterns.push(triangleResult.pattern);
      details.push(`${triangleResult.pattern.name}: ${triangleResult.pattern.description}`);
    }
    const unfilledFVG = fvgs.filter((f2) => !f2.filled);
    if (unfilledFVG.length > 0) {
      const nearest = unfilledFVG[unfilledFVG.length - 1];
      const dist = nearest.kind === "bullish" ? ((price - nearest.top) / price * 100).toFixed(2) : ((nearest.bottom - price) / price * 100).toFixed(2);
      patterns.push({
        name: `FVG ${nearest.kind === "bullish" ? "Alcista" : "Bajista"}`,
        description: `Gap sin llenar entre ${nearest.bottom.toFixed(2)} y ${nearest.top.toFixed(2)} (${dist}% de distancia)`,
        bias: nearest.kind === "bullish" ? "bullish" : "bearish",
        confirmationRule: nearest.kind === "bullish" ? `Precio retrocede a ${nearest.top.toFixed(2)} y rebota para confirmar soporte` : `Precio sube a ${nearest.bottom.toFixed(2)} y rechaza para confirmar resistencia`,
        confirmed: false,
        strength: 45
      });
      details.push(`FVG ${nearest.kind} sin llenar: ${nearest.bottom.toFixed(2)}\u2013${nearest.top.toFixed(2)}`);
    }
    if (rejections.length > 0) {
      const last = rejections[rejections.length - 1];
      patterns.push({
        name: `Rechazo ${last.kind === "bullish" ? "Alcista" : "Bajista"}`,
        description: `Vela de rechazo con mecha ${last.wickRatio.toFixed(1)}\xD7 el cuerpo cerca de ${last.kind === "bullish" ? "soporte" : "resistencia"} ${last.nearLevel.toFixed(2)}`,
        bias: last.kind === "bullish" ? "bullish" : "bearish",
        confirmationRule: last.kind === "bullish" ? "Pr\xF3xima vela cierra por encima del m\xE1ximo de la vela de rechazo" : "Pr\xF3xima vela cierra por debajo del m\xEDnimo de la vela de rechazo",
        confirmed: false,
        strength: 55
      });
      details.push(`Rechazo ${last.kind} en nivel ${last.nearLevel.toFixed(2)}`);
    }
    const nearSupports = levels.filter((l) => l.kind === "support" && l.price < price && (price - l.price) / price < 0.02);
    const nearResistances = levels.filter((l) => l.kind === "resistance" && l.price > price && (l.price - price) / price < 0.02);
    if (nearSupports.length > 0) {
      details.push(`Soporte cercano: ${nearSupports[0].price.toFixed(2)} (${nearSupports[0].touches} toques)`);
    }
    if (nearResistances.length > 0) {
      details.push(`Resistencia cercana: ${nearResistances[0].price.toFixed(2)} (${nearResistances[0].touches} toques)`);
    }
    if (poc) {
      const pocDist = (price - poc.priceLevel) / price * 100;
      details.push(`POC (volumen concentrado): ${poc.priceLevel.toFixed(2)} (${pocDist > 0 ? "+" : ""}${pocDist.toFixed(1)}% del precio)`);
    }
    if (volumeRatio > 2) {
      details.push(`Volumen alto: ${volumeRatio.toFixed(1)}\xD7 el promedio`);
    } else if (volumeRatio < 0.5) {
      details.push(`Volumen bajo: ${volumeRatio.toFixed(1)}\xD7 el promedio \u2014 poca convicci\xF3n`);
    }
    const bullishPatterns = patterns.filter((p) => p.bias === "bullish");
    const bearishPatterns = patterns.filter((p) => p.bias === "bearish");
    const confirmedBullish = bullishPatterns.filter((p) => p.confirmed);
    const confirmedBearish = bearishPatterns.filter((p) => p.confirmed);
    let bias = "neutral";
    let biasStrength = 50;
    let action = "WAIT";
    let reading = "";
    let triggerCondition = null;
    const bullScore = bullishPatterns.reduce((s, p) => s + p.strength, 0);
    const bearScore = bearishPatterns.reduce((s, p) => s + p.strength, 0);
    if (bullScore > bearScore + 30) {
      bias = "bullish";
      biasStrength = Math.min(95, 50 + bullScore - bearScore);
    } else if (bearScore > bullScore + 30) {
      bias = "bearish";
      biasStrength = Math.min(95, 50 + bearScore - bullScore);
    }
    if (confirmedBullish.length >= 2 && volumeRatio >= 1) {
      action = "BUY";
      reading = `${confirmedBullish.map((p) => p.name).join(" + ")} \xB7 Vol ${volumeRatio.toFixed(1)}\xD7`;
    } else if (confirmedBearish.length >= 2) {
      action = "SELL";
      reading = confirmedBearish.map((p) => p.name).join(" + ");
    } else if (bullishPatterns.length > 0 && !bullishPatterns.some((p) => p.confirmed)) {
      action = "WATCH";
      const pending = bullishPatterns.find((p) => !p.confirmed);
      reading = `${pending?.name} en formaci\xF3n`;
      triggerCondition = pending?.confirmationRule ?? null;
    } else if (bearishPatterns.length > 0 && !bearishPatterns.some((p) => p.confirmed)) {
      action = "WATCH";
      const pending = bearishPatterns.find((p) => !p.confirmed);
      reading = `${pending?.name} en formaci\xF3n`;
      triggerCondition = pending?.confirmationRule ?? null;
    } else {
      action = "WAIT";
      reading = "Sin setup claro";
    }
    let forecast = "";
    const nearSup = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price)[0];
    const nearRes = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price)[0];
    if (action === "BUY") {
      const stopPrice = nearSup ? nearSup.price : price * (1 - atrPct / 100 * 2);
      const targetPrice = nearRes ? nearRes.price : price * (1 + atrPct / 100 * 3);
      const rr = price - stopPrice > 0 ? ((targetPrice - price) / (price - stopPrice)).toFixed(1) : "\u221E";
      forecast = `Comprar \u2192 Target $${targetPrice.toFixed(0)} (+${((targetPrice - price) / price * 100).toFixed(1)}%) \xB7 Stop $${stopPrice.toFixed(0)} \xB7 R:R ${rr}:1`;
    } else if (action === "SELL") {
      forecast = `Salir \u2014 ${confirmedBearish.map((p) => p.name).join(" + ")}${nearSup ? ` \xB7 Soporte $${nearSup.price.toFixed(0)}` : ""}`;
    } else if (action === "WATCH") {
      const pending = [...bullishPatterns, ...bearishPatterns].find((p) => !p.confirmed);
      if (pending) {
        forecast = `Esperando: ${pending.confirmationRule}`;
      } else {
        forecast = `Se\xF1ales mixtas \u2014 esperar definici\xF3n`;
      }
    } else {
      forecast = `Sin setup \u2014 preservar capital`;
    }
    let marketPhase = "accumulation";
    let marketPhaseLabel = "";
    const priceAboveEma50 = price > ema50;
    const priceAboveEma200 = price > ema200;
    const ema50AboveEma200 = ema50 > ema200;
    const trendStrong = Math.abs(ema9 - ema50) / ema50 * 100 > 0.5;
    if (priceAboveEma50 && priceAboveEma200 && ema50AboveEma200 && trendStrong) {
      marketPhase = "advance";
      marketPhaseLabel = "Avance \u2014 tendencia alcista activa. Precio sobre medias alineadas al alza.";
    } else if (!priceAboveEma50 && !priceAboveEma200 && !ema50AboveEma200 && trendStrong) {
      marketPhase = "decline";
      marketPhaseLabel = "Ca\xEDda \u2014 tendencia bajista activa. Precio bajo medias alineadas a la baja.";
    } else if (priceAboveEma200 && !trendStrong) {
      marketPhase = "distribution";
      marketPhaseLabel = "Distribuci\xF3n \u2014 consolidaci\xF3n tras subida. Medias laterales, posible techo.";
    } else if (!priceAboveEma200 && !trendStrong) {
      marketPhase = "accumulation";
      marketPhaseLabel = "Acumulaci\xF3n \u2014 consolidaci\xF3n tras ca\xEDda. Medias laterales, posible piso.";
    } else if (priceAboveEma200 && ema9 < ema21) {
      marketPhase = "distribution";
      marketPhaseLabel = "Distribuci\xF3n \u2014 precio sobre EMA200 pero momentum d\xE9bil. Precauci\xF3n.";
    } else if (!priceAboveEma200 && ema9 > ema21) {
      marketPhase = "accumulation";
      marketPhaseLabel = "Acumulaci\xF3n \u2014 precio bajo EMA200 pero momentum mejorando. Posible reversi\xF3n.";
    }
    const emaAligned = ema9 > ema21 && ema21 > ema50 || ema9 < ema21 && ema21 < ema50;
    const ph = triangleResult.pivotHighs;
    const pl = triangleResult.pivotLows;
    let structTrend = "ranging";
    if (ph.length >= 2 && pl.length >= 2) {
      const hh = ph[ph.length - 1].price > ph[ph.length - 2].price;
      const hl = pl[pl.length - 1].price > pl[pl.length - 2].price;
      if (hh && hl) structTrend = "uptrend";
      const lh = ph[ph.length - 1].price < ph[ph.length - 2].price;
      const ll = pl[pl.length - 1].price < pl[pl.length - 2].price;
      if (lh && ll) structTrend = "downtrend";
    }
    const patternRates = {
      "Tri\xE1ngulo Ascendente": 68,
      "Tri\xE1ngulo Descendente": 58,
      "Tri\xE1ngulo Sim\xE9trico": 65,
      "Tendencia bajista": 55,
      "Tendencia alcista": 55,
      "RSI Sobreventa": 60,
      "RSI Sobrecompra": 60,
      "FVG Alcista": 45,
      "FVG Bajista": 45,
      "Rechazo Alcista": 50,
      "Rechazo Bajista": 50
    };
    const phaseBonus = {
      accumulation: { bullish: 20, bearish: -15 },
      advance: { bullish: 15, bearish: -10 },
      distribution: { bearish: 20, bullish: -15 },
      decline: { bearish: 15, bullish: -10 }
    };
    const patScores = patterns.map((p) => {
      let s = patternRates[p.name] || 50;
      if (p.confirmed) s += 15;
      else s -= 10;
      return Math.min(100, Math.max(0, s * (p.strength / 100) + s * 0.3));
    });
    const csPattern = patScores.length > 0 ? patScores.reduce((a, b) => a + b, 0) / patScores.length : 30;
    const phaseMod = phaseBonus[marketPhase]?.[bias] || 0;
    const csPhase = Math.min(100, Math.max(0, 50 + phaseMod + (patterns.some((p) => p.confirmed) ? 10 : 0)));
    const csMtf = 60;
    const isBreakout = patterns.some((p) => p.confirmed);
    let csVolume = 50;
    if (isBreakout && volumeRatio >= 2) csVolume = 95;
    else if (isBreakout && volumeRatio >= 1.5) csVolume = 80;
    else if (volumeRatio >= 1) csVolume = 60;
    else if (volumeRatio >= 0.5) csVolume = 35;
    else csVolume = 15;
    let csStructure = 50;
    if (structTrend === "uptrend" && bias === "bullish") csStructure = 80;
    else if (structTrend === "downtrend" && bias === "bearish") csStructure = 80;
    else if (structTrend === "uptrend" && bias === "bearish") csStructure = 25;
    else if (structTrend === "downtrend" && bias === "bullish") csStructure = 30;
    let csMomentum = 50;
    if (bias === "bullish" && rsiVal < 30) csMomentum += 20;
    if (bias === "bearish" && rsiVal > 70) csMomentum += 20;
    if (emaAligned) csMomentum += 15;
    const csTotal = Math.min(100, Math.max(
      0,
      csPattern * 0.25 + csPhase * 0.2 + csMtf * 0.15 + csVolume * 0.2 + csStructure * 0.1 + csMomentum * 0.1
    ));
    const csLabel = csTotal >= 85 ? "Alta certeza" : csTotal >= 75 ? "Entrada fuerte" : csTotal >= 60 ? "Entrada moderada" : csTotal >= 40 ? "Observar" : "Sin setup";
    const csReasons = [];
    if (csPattern >= 70) csReasons.push(`Patr\xF3n fuerte (${csPattern.toFixed(0)})`);
    if (csPhase >= 70) csReasons.push(`Fase alineada (${marketPhase})`);
    if (csVolume >= 80) csReasons.push(`Volumen confirma (${volumeRatio.toFixed(1)}\xD7)`);
    if (csStructure >= 70) csReasons.push(`Estructura ${structTrend}`);
    if (csMomentum >= 70) csReasons.push(`Momentum fuerte`);
    if (csReasons.length === 0) csReasons.push("Contexto insuficiente");
    const contextScore = {
      total: Math.round(csTotal),
      pattern: Math.round(csPattern),
      phase: Math.round(csPhase),
      mtf: Math.round(csMtf),
      volume: Math.round(csVolume),
      structure: Math.round(csStructure),
      momentum: Math.round(csMomentum),
      label: csLabel,
      reasons: csReasons
    };
    return {
      timestamp: (/* @__PURE__ */ new Date()).toISOString(),
      symbol,
      timeframe,
      price,
      patterns,
      levels,
      fvgs,
      rejections,
      volumeProfile,
      ema9,
      ema21,
      ema50,
      ema200,
      rsi: rsiVal,
      atr: atrVal,
      atrPct,
      volumeRatio,
      bias,
      biasStrength,
      action,
      reading,
      forecast,
      details,
      triggerCondition,
      marketPhase,
      marketPhaseLabel,
      contextScore,
      pivotHighs: triangleResult.pivotHighs,
      pivotLows: triangleResult.pivotLows
    };
  }

  // portal/lib/projection.ts
  function toSec(t) {
    return typeof t === "number" ? t : Math.floor(new Date(t).getTime() / 1e3);
  }
  function computeProjection(candles, horizon = 20, lookback = 60) {
    const n = Math.min(lookback, candles.length);
    if (n < 20) return null;
    const win = candles.slice(-n);
    const last = win[n - 1];
    if (!(last.close > 0)) return null;
    const y = win.map((c) => Math.log(c.close));
    const totalVol = win.reduce((s, c) => s + Math.max(c.volume ?? 0, 0), 0);
    const w = win.map((c) => totalVol > 0 ? Math.max(c.volume ?? 0, 0) / totalVol : 1 / n);
    const mx = w.reduce((s, wi, i) => s + wi * i, 0);
    const my = w.reduce((s, wi, i) => s + wi * y[i], 0);
    let sxx = 0, sxy = 0, syy = 0;
    for (let i = 0; i < n; i++) {
      sxx += w[i] * (i - mx) ** 2;
      sxy += w[i] * (i - mx) * (y[i] - my);
      syy += w[i] * (y[i] - my) ** 2;
    }
    const slope2 = sxx > 0 ? sxy / sxx : 0;
    const r2 = sxx > 0 && syy > 0 ? Math.min(1, sxy * sxy / (sxx * syy)) : 0;
    const effSlope = slope2 * r2;
    const rets = [];
    for (let i = 1; i < n; i++) rets.push(y[i] - y[i - 1]);
    const mr = rets.reduce((s, r) => s + r, 0) / rets.length;
    const sigma = Math.sqrt(rets.reduce((s, r) => s + (r - mr) ** 2, 0) / Math.max(1, rets.length - 1));
    let upVol = 0, allVol = 0;
    for (let i = 1; i < n; i++) {
      const v = Math.max(win[i].volume ?? 0, 0);
      allVol += v;
      if (win[i].close > win[i - 1].close) upVol += v;
    }
    const volumeUpShare = allVol > 0 ? upVol / allVol : 0.5;
    const t0 = toSec(last.time);
    const step = Math.max(1, t0 - toSec(win[n - 2].time));
    const central = [{ time: t0, value: last.close }];
    const upper = [{ time: t0, value: last.close }];
    const lower = [{ time: t0, value: last.close }];
    for (let h = 1; h <= horizon; h++) {
      const mid = last.close * Math.exp(effSlope * h);
      const band = sigma * Math.sqrt(h);
      const time = t0 + step * h;
      central.push({ time, value: mid });
      upper.push({ time, value: mid * Math.exp(band) });
      lower.push({ time, value: mid * Math.exp(-band) });
    }
    const movePct = (Math.exp(effSlope * horizon) - 1) * 100;
    const rangePct = (Math.exp(sigma * Math.sqrt(horizon)) - 1) * 100;
    const direction = Math.abs(movePct) < rangePct * 0.25 ? "flat" : movePct > 0 ? "up" : "down";
    const strength = r2 >= 0.6 ? "clara" : r2 >= 0.3 ? "moderada" : "d\xE9bil";
    return {
      horizon,
      lookback: n,
      central,
      upper,
      lower,
      trendPctPerBar: (Math.exp(effSlope) - 1) * 100,
      r2,
      sigmaPctPerBar: sigma * 100,
      volumeUpShare,
      direction,
      strength,
      endCentral: central[horizon].value,
      endUpper: upper[horizon].value,
      endLower: lower[horizon].value
    };
  }

  // research/e23/e23.ts
  var E = {};
  E.SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX", "LTC"];
  E.START = Date.UTC(2021, 0, 1);
  E.END = Date.UTC(2026, 11, 8);
  E.DEV_FROM = Date.UTC(2021, 2, 1);
  E.DEV_END = Date.UTC(2024, 6, 1);
  E.COST = 25e-4;
  E.W = 500;
  E.HP = 48;
  E.HF = 12;
  E.HPROJ = 20;
  E.MIN_N = 100;
  E.STEP = { "1h": 1, "4h": 1 };
  E.data = {};
  E.trades = [];
  E.misc = {};
  E.status = {};
  E.holdoutAccess = [];
  E.fetchSeries = async function(sym) {
    const out = [];
    let s = E.START;
    while (s < E.END) {
      let r, tries = 0;
      while (true) {
        try {
          r = await fetch(`${E.BASE || ""}/api/v3/klines?symbol=${sym}USDT&interval=1h&startTime=${s}&endTime=${E.END - 1}&limit=1000`);
          if (r.status === 200) break;
        } catch (e) {
        }
        if (++tries > 6) throw new Error("fetch fail " + sym);
        await new Promise((z) => setTimeout(z, 2e3 * tries));
      }
      const k = await r.json();
      if (!k.length) break;
      for (const x of k) {
        if (x[6] >= E.END) continue;
        out.push({ time: x[0] / 1e3, open: +x[1], high: +x[2], low: +x[3], close: +x[4], volume: +x[5] });
      }
      s = k[k.length - 1][0] + 36e5;
    }
    return out;
  };
  E.download = async function() {
    E.status = { dl: 0, err: [] };
    for (const s of E.SYMS) {
      try {
        E.data[s] = await E.fetchSeries(s);
      } catch (e) {
        E.status.err.push(String(e));
      }
      E.status.dl++;
    }
    E.status.dlOk = true;
  };
  E.agg4h = function(h1) {
    const out = [];
    let cur = null, cnt = 0;
    for (const c of h1) {
      const b = Math.floor(c.time / 14400) * 14400;
      if (!cur || cur.time !== b) {
        if (cur && cnt === 4) out.push(cur);
        cur = { time: b, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume };
        cnt = 1;
      } else {
        cur.high = Math.max(cur.high, c.high);
        cur.low = Math.min(cur.low, c.low);
        cur.close = c.close;
        cur.volume += c.volume;
        cnt++;
      }
    }
    if (cur && cnt === 4) out.push(cur);
    return out;
  };
  function keyOf(p) {
    const ts = [];
    for (const l of p.lines) for (const pt of l.points) ts.push(+pt.time);
    return `${p.nameEn}|${p.bias}|${ts.length ? Math.min(...ts) : 0}|${ts.length ? Math.max(...ts) : p.description}`;
  }
  E.runSeries = function(sym, tf, cs, tFrom, tTo, i0, budgetMs, st) {
    st = st || { seen: /* @__PURE__ */ new Set(), prevConf: /* @__PURE__ */ new Set(), prevAct: "", i: Math.max(E.W - 1, 0) };
    const n = cs.length, tStart = Date.now(), step = E.STEP[tf] || 1;
    let i = i0 ?? st.i;
    for (; i < n - 1; i += step) {
      if (budgetMs && Date.now() - tStart > budgetMs) break;
      const tEntry = cs[i + 1].time * 1e3;
      if (tEntry >= tTo) {
        i = n;
        break;
      }
      const win = cs.slice(i - E.W + 1, i + 1);
      const inRange = tEntry >= tFrom;
      const P = cs[i + 1].open;
      const pats = detectChartPatterns(win);
      const conf = /* @__PURE__ */ new Set();
      for (const p of pats) {
        if (p.status !== "confirmed") continue;
        const k = keyOf(p);
        conf.add(k);
        if (st.prevConf.has(k) || st.seen.has(k)) continue;
        st.seen.add(k);
        if (!inRange || st.warm !== true) continue;
        const u = `P:${p.nameEn}:${p.bias}`;
        const long = p.bias === "bullish";
        const ok = p.stop != null && p.target != null && (long ? p.stop < P && P < p.target : p.target < P && P < p.stop);
        if (!ok) {
          E.misc[u + ":noop"] = (E.misc[u + ":noop"] || 0) + 1;
          continue;
        }
        let exit = NaN, x = "time";
        const jmax = Math.min(i + E.HP, n - 1);
        if (jmax < i + E.HP) continue;
        for (let j = i + 1; j <= jmax; j++) {
          const hitStop = long ? cs[j].low <= p.stop : cs[j].high >= p.stop;
          const hitTgt = long ? cs[j].high >= p.target : cs[j].low <= p.target;
          if (hitStop) {
            exit = p.stop;
            x = "stop";
            break;
          }
          if (hitTgt) {
            exit = p.target;
            x = "target";
            break;
          }
        }
        if (isNaN(exit)) exit = cs[jmax].close;
        const g = long ? exit / P - 1 : 1 - exit / P;
        let lastPivot = 0;
        for (const l of p.lines) for (const pt of l.points) lastPivot = Math.max(lastPivot, +pt.time);
        const barSec = cs[1].time - cs[0].time;
        E.trades.push({ u, tf, sym, t: tEntry, r: g - E.COST, fresh: (cs[i].time - lastPivot) / barSec <= 30, x });
      }
      st.prevConf = conf;
      if (i + E.HPROJ < n && inRange && st.warm === true) {
        for (const cp of detectCandlePatterns(win, 15)) {
          if (cp.strength < 2 || cp.idx !== win.length - 1) continue;
          const g = cs[i + E.HF].close / P - 1;
          E.trades.push({ u: `V:${cp.nameEn}:${cp.bias}`, tf, sym, t: tEntry, r: (cp.bias === "bullish" ? g : -g) - E.COST });
        }
      }
      const a = analyzeMarket(win, sym, tf);
      if (i + E.HPROJ < n && inRange && st.warm === true) {
        const g = cs[i + E.HF].close / P - 1;
        if ((a.action === "BUY" || a.action === "SELL") && a.action !== st.prevAct) {
          E.trades.push({ u: `A:${a.action}`, tf, sym, t: tEntry, r: (a.action === "BUY" ? g : -g) - E.COST });
        }
        if (a.bias !== "neutral" && i % 6 === 0) {
          (E.misc.cs = E.misc.cs || []).push([tEntry, a.contextScore.total, a.bias === "bullish" ? g : -g]);
        }
        if (i % 5 === 0) {
          const pr = computeProjection(win, E.HPROJ, 60);
          if (pr) {
            const end = cs[i + E.HPROJ].close;
            (E.misc.cov = E.misc.cov || []).push([tEntry, end >= pr.endLower && end <= pr.endUpper ? 1 : 0]);
            if (pr.direction !== "flat") {
              const g2 = end / P - 1;
              E.trades.push({ u: `R:${pr.direction}`, tf, sym, t: tEntry, r: (pr.direction === "up" ? g2 : -g2) - E.COST });
            }
          }
        }
      }
      st.prevAct = a.action;
      st.warm = true;
    }
    st.i = i;
    st.done = i >= n - 1;
    return st;
  };
  E.run = async function(part) {
    const tFrom = part === "dev" ? E.DEV_FROM : E.DEV_END, tTo = part === "dev" ? E.DEV_END : E.END;
    if (part === "holdout") E.holdoutAccess.push((/* @__PURE__ */ new Date()).toISOString());
    E.trades = [];
    E.misc = {};
    E.status.run = { part, done: 0, total: E.SYMS.length * 2, ok: false, t0: Date.now() };
    for (const sym of E.SYMS) {
      const h1 = E.data[sym];
      if (!h1) continue;
      for (const tf of ["1h", "4h"]) {
        const cs = tf === "1h" ? h1 : E.agg4h(h1);
        let i0 = E.W - 1;
        while (i0 < cs.length && cs[i0].time * 1e3 < tFrom - 0) i0++;
        i0 = Math.max(E.W - 1, i0 - 50);
        let st = void 0, first = true;
        do {
          st = E.runSeries(sym, tf, cs, tFrom, tTo, first ? i0 : void 0, 200, st);
          first = false;
          E.status.run.at = `${sym} ${tf} ${st.i}/${cs.length}`;
          await new Promise((z) => setTimeout(z, 0));
        } while (!st.done);
        E.status.run.done++;
      }
    }
    E.status.run.ok = true;
    E.status.run.ms = Date.now() - E.status.run.t0;
  };
  function rng(seed) {
    let s = seed >>> 0;
    return () => {
      s = s + 1831565813 | 0;
      let t = Math.imul(s ^ s >>> 15, 1 | s);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }
  E.pBoot = function(ts, rs, seed = 23) {
    const days = /* @__PURE__ */ new Map();
    for (let i = 0; i < ts.length; i++) {
      const d = Math.floor(ts[i] / 864e5);
      const v = days.get(d) || [0, 0];
      v[0] += rs[i];
      v[1]++;
      days.set(d, v);
    }
    const arr = [...days.values()], m = arr.length, R = rng(seed);
    let le = 0;
    for (let b = 0; b < 2e3; b++) {
      let s = 0, c = 0;
      for (let k = 0; k < m; k++) {
        const v = arr[R() * m | 0];
        s += v[0];
        c += v[1];
      }
      if (c > 0 && s / c <= 0) le++;
    }
    return (le + 1) / 2001;
  };
  function wilson(k, n) {
    if (!n) return [0, 0];
    const z = 1.96, p = k / n, d = 1 + z * z / n, c = p + z * z / (2 * n), h = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n));
    return [(c - h) / d, (c + h) / d];
  }
  E.stat = function(tr) {
    const n = tr.length;
    if (!n) return { n: 0 };
    let w = 0, gs = 0, ls = 0, s = 0;
    for (const t of tr) {
      s += t.r;
      if (t.r > 0) {
        w++;
        gs += t.r;
      } else ls -= t.r;
    }
    const ci = wilson(w, n);
    return { n, hit: w / n, lo: ci[0], hi: ci[1], avgW: w ? gs / w : 0, avgL: n - w ? -ls / (n - w) : 0, ev: s / n, pf: ls > 0 ? gs / ls : Infinity, p: E.pBoot(tr.map((t) => t.t), tr.map((t) => t.r)) };
  };
  E.summary = function() {
    const by = /* @__PURE__ */ new Map();
    for (const t of E.trades) {
      if (!by.has(t.u)) by.set(t.u, []);
      by.get(t.u).push(t);
    }
    const rows = [];
    for (const [u, tr] of by) {
      const s = E.stat(tr);
      s.u = u;
      s.noop = E.misc[u + ":noop"] || 0;
      s.h1 = E.stat(tr.filter((t) => t.tf === "1h"));
      s.h4 = E.stat(tr.filter((t) => t.tf === "4h"));
      if (u[0] === "P") {
        s.fresh = E.stat(tr.filter((t) => t.fresh));
        const x = {};
        for (const t of tr) x[t.x] = (x[t.x] || 0) + 1;
        s.x = x;
      }
      rows.push(s);
    }
    const el = rows.filter((r) => r.n >= E.MIN_N).sort((a, b) => a.p - b.p);
    const m = el.length;
    let kmax = -1;
    el.forEach((r, i) => {
      if (r.p <= 0.05 * (i + 1) / m) kmax = i;
    });
    el.forEach((r, i) => {
      r.bh = i <= kmax && r.ev > 0 && r.pf > 1;
    });
    rows.sort((a, b) => a.u < b.u ? -1 : 1);
    const out = { rows, nTests: m, passed: el.filter((r) => r.bh).map((r) => r.u) };
    if (E.misc.cov) {
      const c = E.misc.cov;
      const k = c.reduce((s, v) => s + v[1], 0);
      out.cov = { n: c.length, cov: k / c.length, ci: wilson(k, c.length) };
    }
    if (E.misc.cs) out.cs = E.icCS(E.misc.cs);
    return out;
  };
  function rank(a) {
    const idx = a.map((v, i2) => [v, i2]).sort((x, y) => x[0] - y[0]);
    const r = new Array(a.length);
    let i = 0;
    while (i < idx.length) {
      let j = i;
      while (j + 1 < idx.length && idx[j + 1][0] === idx[i][0]) j++;
      for (let k = i; k <= j; k++) r[idx[k][1]] = (i + j) / 2;
      i = j + 1;
    }
    return r;
  }
  function corr(x, y) {
    const n = x.length;
    let mx = 0, my = 0;
    for (let i = 0; i < n; i++) {
      mx += x[i];
      my += y[i];
    }
    mx /= n;
    my /= n;
    let a = 0, b = 0, c = 0;
    for (let i = 0; i < n; i++) {
      a += (x[i] - mx) * (y[i] - my);
      b += (x[i] - mx) ** 2;
      c += (y[i] - my) ** 2;
    }
    return b && c ? a / Math.sqrt(b * c) : 0;
  }
  E.icCS = function(rows) {
    const ic = corr(rank(rows.map((r) => r[1])), rank(rows.map((r) => r[2])));
    const wk = /* @__PURE__ */ new Map();
    for (const r of rows) {
      const w = Math.floor(r[0] / 6048e5);
      if (!wk.has(w)) wk.set(w, []);
      wk.get(w).push(r);
    }
    const arr = [...wk.values()], R = rng(7);
    let le = 0;
    const B = 300;
    for (let b = 0; b < B; b++) {
      const s = [];
      for (let k = 0; k < arr.length; k++) for (const r of arr[R() * arr.length | 0]) s.push(r);
      if (corr(rank(s.map((r) => r[1])), rank(s.map((r) => r[2]))) <= 0) le++;
    }
    const bucket = (lo, hi) => {
      const s = rows.filter((r) => r[1] >= lo && r[1] < hi);
      return { n: s.length, ev: s.length ? s.reduce((a, r) => a + r[2], 0) / s.length - E.COST : 0 };
    };
    return { n: rows.length, ic, p: (le + 1) / (B + 1), b: { "<40": bucket(0, 40), "40-60": bucket(40, 60), "60-75": bucket(60, 75), ">=75": bucket(75, 101) } };
  };
  var f = (x, d = 2) => (x * 100).toFixed(d);
  E.line = function(r) {
    return r.n ? `${r.u || ""} n${r.n} hit${f(r.hit, 1)}(${f(r.lo, 0)}-${f(r.hi, 0)}) W${f(r.avgW)} L${f(r.avgL)} EV${f(r.ev, 3)} PF${r.pf.toFixed(2)} p${r.p.toFixed(3)}${r.bh ? " BH" : ""}` : "n0";
  };
  E.report = function(a = 0, b = 99) {
    const s = E._sum || (E._sum = E.summary());
    return s.rows.slice(a, b).map(E.line).join("\n");
  };
  globalThis.E23 = E;
  var e23_default = E;
})();

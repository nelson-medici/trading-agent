(() => {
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
  function detectChartPatterns(candles, max = 8) {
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
    return unique.slice(0, max);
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
  function patternLastTime(p) {
    let last = -Infinity;
    for (const l of p.lines) for (const pt of l.points) last = Math.max(last, timeToNum(pt.time));
    return last;
  }
  function isFreshPattern(p, candles, maxBars = 30) {
    if (candles.length === 0) return false;
    const cutoff = timeToNum(candles[Math.max(0, candles.length - 1 - maxBars)].time);
    return patternLastTime(p) >= cutoff;
  }
  function patternPhase(p, candles, freshBars = 30) {
    if (p.status !== "confirmed") return "formando";
    return isFreshPattern(p, candles, freshBars) ? "vigente" : "pasado";
  }
  function patternOutcome(p, candles) {
    if (p.entry == null || p.stop == null || p.target == null) return null;
    const up = p.bias === "bullish";
    if (up ? !(p.stop < p.entry && p.entry < p.target) : !(p.target < p.entry && p.entry < p.stop)) return null;
    const lastT = patternLastTime(p);
    let i = candles.findIndex((c) => timeToNum(c.time) > lastT);
    if (i < 0) return null;
    for (; i < candles.length; i++) {
      if (up ? candles[i].close > p.entry : candles[i].close < p.entry) break;
    }
    if (i >= candles.length) return null;
    for (let j = i + 1; j < candles.length; j++) {
      const c = candles[j];
      const hitStop = up ? c.low <= p.stop : c.high >= p.stop;
      const hitTarget = up ? c.high >= p.target : c.low <= p.target;
      if (hitStop) return "stop";
      if (hitTarget) return "objetivo";
    }
    return "abierto";
  }
  var PHASE_ORDER = { formando: 0, vigente: 1, pasado: 2 };
  function listPatterns(patterns, candles, freshBars = 30) {
    return dedupePatterns(patterns).map((p) => {
      const phase = patternPhase(p, candles, freshBars);
      return { p, phase, outcome: phase === "formando" ? null : patternOutcome(p, candles) };
    }).sort((a, b) => PHASE_ORDER[a.phase] - PHASE_ORDER[b.phase] || patternLastTime(b.p) - patternLastTime(a.p));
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
    const flatUpper = [{ time: t0, value: last.close }];
    const flatLower = [{ time: t0, value: last.close }];
    for (let h = 1; h <= horizon; h++) {
      const mid = last.close * Math.exp(effSlope * h);
      const band = sigma * Math.sqrt(h);
      const time = t0 + step * h;
      central.push({ time, value: mid });
      upper.push({ time, value: mid * Math.exp(band) });
      lower.push({ time, value: mid * Math.exp(-band) });
      flatUpper.push({ time, value: last.close * Math.exp(band) });
      flatLower.push({ time, value: last.close * Math.exp(-band) });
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
      endLower: lower[horizon].value,
      flatUpper,
      flatLower,
      endFlatUpper: flatUpper[horizon].value,
      endFlatLower: flatLower[horizon].value
    };
  }

  // portal/lib/chartAnalysis.ts
  var toSec2 = (t) => typeof t === "number" ? t : Math.floor(new Date(t).getTime() / 1e3);
  function zigzag(candles, minPct) {
    const n = candles.length;
    if (n < 3 || !(minPct > 0)) return [];
    const out = [];
    let dir = 0;
    let hiIdx = 0, loIdx = 0;
    for (let i = 1; i < n; i++) {
      if (candles[i].high > candles[hiIdx].high) hiIdx = i;
      if (candles[i].low < candles[loIdx].low) loIdx = i;
      const hi = candles[hiIdx].high, lo = candles[loIdx].low;
      if (dir >= 0 && hiIdx < i && (hi - candles[i].low) / hi * 100 >= minPct && (dir === 1 || hiIdx > loIdx || dir === 0)) {
        if (dir === 0 && loIdx < hiIdx && (hi - lo) / lo * 100 >= minPct) out.push(mk(candles, loIdx, "low"));
        out.push(mk(candles, hiIdx, "high"));
        dir = -1;
        loIdx = i;
      } else if (dir <= 0 && loIdx < i && (candles[i].high - lo) / lo * 100 >= minPct && (dir === -1 || loIdx > hiIdx || dir === 0)) {
        if (dir === 0 && hiIdx < loIdx && (hi - lo) / hi * 100 >= minPct) out.push(mk(candles, hiIdx, "high"));
        out.push(mk(candles, loIdx, "low"));
        dir = 1;
        hiIdx = i;
      }
    }
    return out;
  }
  function mk(candles, idx, kind) {
    return { idx, time: toSec2(candles[idx].time), price: kind === "high" ? candles[idx].high : candles[idx].low, kind };
  }
  function majorSwings(candles, atrPct, maxSwings = 9) {
    let pct = Math.max(atrPct * 3, 0.2);
    let swings = zigzag(candles, pct);
    for (let k = 0; k < 30 && swings.length > maxSwings; k++) {
      pct *= 1.3;
      swings = zigzag(candles, pct);
    }
    return { swings, pct };
  }
  var SWING_WINDOW = 220;
  function analysisSwings(candles, atrPct) {
    const off = Math.max(0, candles.length - SWING_WINDOW);
    const r = majorSwings(off > 0 ? candles.slice(off) : candles, atrPct);
    return { swings: r.swings.map((s) => ({ ...s, idx: s.idx + off })), pct: r.pct };
  }
  var FIB_RATIOS = [0.382, 0.5, 0.618, 0.786];
  function zigzagPath(price, target, t0, step, horizon) {
    const stops = [[0.2, 0.45], [0.35, 0.25], [0.6, 0.8], [0.75, 0.6], [1, 1]];
    const pts = [{ time: t0, value: price }];
    let lastBar = 0;
    for (const [ft, fp] of stops) {
      const bar = Math.max(lastBar + 1, Math.round(ft * horizon));
      lastBar = bar;
      pts.push({ time: t0 + step * bar, value: price + (target - price) * fp });
    }
    return pts;
  }
  var BREAK_MAX_BARS = 40;
  function readTrendline(candles, a, b, role, atrAbs, horizon) {
    const n = candles.length;
    if (b.idx <= a.idx || !(atrAbs > 0)) return null;
    const sup = role === "soporte";
    const slope2 = (b.price - a.price) / (b.idx - a.idx);
    const at = (i) => b.price + slope2 * (i - b.idx);
    const tol = 0.3 * atrAbs;
    const beyond = (i) => sup ? candles[i].close < at(i) - tol : candles[i].close > at(i) + tol;
    const back = (i) => sup ? candles[i].close > at(i) + tol : candles[i].close < at(i) - tol;
    const reach = (i) => sup ? candles[i].low <= at(i) + tol : candles[i].high >= at(i) - tol;
    let brk = -1;
    for (let i = b.idx + 1; i < n; i++) if (beyond(i)) {
      brk = i;
      break;
    }
    const touches = [];
    let lastTouch = -10;
    const lastForTouches = brk >= 0 ? brk - 1 : n - 1;
    for (let i = a.idx; i <= lastForTouches; i++) {
      if (!reach(i) || beyond(i)) continue;
      if (i - lastTouch >= 3) touches.push({ time: toSec2(candles[i].time), value: at(i) });
      lastTouch = i;
    }
    let state = "vigente";
    let retest = -1;
    if (brk >= 0) {
      if (back(n - 1) && n - 1 > brk) state = "ruptura falsa";
      else {
        for (let i = brk + 2; i < n; i++) {
          const touchesBack = sup ? candles[i].high >= at(i) - tol : candles[i].low <= at(i) + tol;
          if (touchesBack && !back(i)) {
            retest = i;
            break;
          }
        }
        state = retest >= 0 ? "retesteo" : "ruptura";
      }
    }
    const endVal = at(n - 1 + horizon);
    if (!(endVal > 0)) return null;
    const tEnd = toSec2(candles[n - 1].time) + Math.max(1, toSec2(candles[n - 1].time) - toSec2(candles[n - 2].time)) * horizon;
    return {
      role,
      rising: slope2 > 0,
      state,
      touches,
      valueNow: at(n - 1),
      points: [{ time: a.time, value: a.price }, { time: b.time, value: b.price }, { time: tEnd, value: endVal }],
      breakPoint: brk >= 0 ? { time: toSec2(candles[brk].time), value: at(brk) } : null,
      retestPoint: retest >= 0 ? { time: toSec2(candles[retest].time), value: at(retest) } : null,
      barsSinceBreak: brk >= 0 ? n - 1 - brk : null
    };
  }
  function readTrendlines(candles, swings, atrPct, horizon) {
    const n = candles.length;
    if (n < 30) return [];
    const price = candles[n - 1].close;
    const atrAbs = atrPct / 100 * price;
    const out = [];
    for (const role of ["soporte", "resistencia"]) {
      const two = swings.filter((s) => s.kind === (role === "soporte" ? "low" : "high")).slice(-2);
      if (two.length < 2) continue;
      const tl = readTrendline(candles, two[0], two[1], role, atrAbs, horizon);
      if (!tl) continue;
      if (Math.abs(tl.valueNow - price) > 6 * atrAbs) continue;
      if (tl.barsSinceBreak != null && tl.barsSinceBreak > BREAK_MAX_BARS) continue;
      out.push(tl);
    }
    return out;
  }
  function trendlineReasons(lines) {
    return lines.map((tl) => {
      const sup = tl.role === "soporte";
      const name = `L\xEDnea de ${tl.role} (${tl.touches.length} toque${tl.touches.length === 1 ? "" : "s"})`;
      if (tl.state === "vigente") return { text: `${name}: el precio la respeta`, dir: 0 };
      if (tl.state === "ruptura falsa") return { text: `${name}: ruptura falsa, el precio volvi\xF3`, dir: sup ? 1 : -1 };
      const what = tl.state === "retesteo" ? "rota y retesteada" : "rota";
      return { text: `${name}: ${what} hacia ${sup ? "abajo" : "arriba"}`, dir: sup ? -1 : 1 };
    });
  }
  function buildDrawing(inp) {
    const { candles, price, atrPct, levels, horizon, lean, bull, bear } = inp;
    const n = candles.length;
    const empty = { swings: [], lines: [], boxes: [], fib: null, breakout: null, poc: null, swingPct: 0, trendlines: [], marks: [] };
    if (n < 30 || !(price > 0)) return empty;
    const t0 = toSec2(candles[n - 1].time);
    const step = Math.max(1, t0 - toSec2(candles[n - 2].time));
    const tEnd = t0 + step * horizon;
    const atrAbs = atrPct / 100 * price;
    const { swings: all, pct } = analysisSwings(candles, atrPct);
    const structOf = (s) => {
      const prev = all.filter((x) => x.kind === s.kind && x.idx < s.idx).pop();
      if (!prev) return void 0;
      return s.kind === "high" ? s.price > prev.price ? "HH" : "LH" : s.price > prev.price ? "HL" : "LL";
    };
    const swings = all.slice(-6).map((s, i) => ({ ...s, label: String.fromCharCode(65 + i), struct: structOf(s) }));
    const lines = [];
    if (swings.length >= 1) {
      const pts = swings.map((s) => ({ time: s.time, value: s.price }));
      const lastSw = swings[swings.length - 1];
      let ext = -1;
      for (let i = lastSw.idx + 1; i < n; i++) {
        if (ext < 0 || (lastSw.kind === "high" ? candles[i].low < candles[ext].low : candles[i].high > candles[ext].high)) ext = i;
      }
      if (ext > 0) pts.push({ time: toSec2(candles[ext].time), value: lastSw.kind === "high" ? candles[ext].low : candles[ext].high });
      if (pts.length >= 2) lines.push({ id: "zigzag", tone: "zigzag", points: pts });
    }
    const trendlines = inp.trendlines ?? readTrendlines(candles, all, atrPct, horizon);
    const marks = [];
    for (const tl of trendlines) {
      lines.push({ id: `line-${tl.role}`, tone: tl.role === "soporte" ? "line-support" : "line-resistance", points: tl.points, dashed: tl.state !== "vigente" });
      for (const t of tl.touches) marks.push({ id: `touch-${tl.role}-${t.time}`, time: t.time, price: t.value, text: "\u25CB", tone: tl.role, kind: "touch" });
      if (tl.breakPoint) marks.push({ id: `break-${tl.role}`, time: tl.breakPoint.time, price: tl.breakPoint.value, text: tl.state === "ruptura falsa" ? "ruptura falsa" : "ruptura", tone: tl.role, kind: "event" });
      marks.push({ id: `name-${tl.role}`, time: t0, price: tl.valueNow, text: `${tl.role} \xB7 ${tl.touches.length} toques`, tone: tl.role, kind: "event" });
      if (tl.retestPoint) marks.push({ id: `retest-${tl.role}`, time: tl.retestPoint.time, price: tl.retestPoint.value, text: "retesteo", tone: tl.role, kind: "event" });
    }
    let fib = null;
    let best = 0;
    for (let i = 1; i < all.length; i++) {
      const move = Math.abs(all[i].price - all[i - 1].price);
      if (move > best) {
        best = move;
        const from = all[i - 1], to = all[i];
        fib = { from, to, levels: FIB_RATIOS.map((r) => ({ ratio: r, price: to.price + (from.price - to.price) * r })) };
      }
    }
    const half = Math.max(atrAbs * 0.35, price * 1e-3);
    const zoneFrom = toSec2(candles[Math.max(0, n - 1 - Math.min(n - 1, 160))].time);
    const boxes = [];
    const sup = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price).slice(0, 2);
    const res = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price).slice(0, 2);
    sup.forEach((l, i) => boxes.push({
      id: `sup-${i}`,
      fromTime: zoneFrom,
      toTime: null,
      top: l.price + half,
      bottom: l.price - half,
      tone: "support",
      label: i === 0 ? "Soporte" : "Soporte mayor",
      note: `${l.touches} toques`
    }));
    res.forEach((l, i) => boxes.push({
      id: `res-${i}`,
      fromTime: zoneFrom,
      toTime: null,
      top: l.price + half,
      bottom: l.price - half,
      tone: "resistance",
      label: i === 0 ? "Resistencia" : "Resistencia mayor",
      note: `${l.touches} toques`
    }));
    const boxFrom = t0 + step * Math.max(1, Math.round(horizon * 0.6));
    const addSide = (s, up, main) => {
      if (!s || s.target == null) return;
      if (up ? s.target <= price : s.target >= price) return;
      lines.push({ id: up ? "path-up" : "path-down", tone: main ? "path-main" : "path-alt", points: zigzagPath(price, s.target, t0, step, horizon) });
      boxes.push({
        id: up ? "target-up" : "target-down",
        fromTime: boxFrom,
        toTime: tEnd,
        top: s.target + half,
        bottom: s.target - half,
        tone: up ? "target-up" : "target-down",
        label: up ? "Objetivo alcista" : "Objetivo bajista",
        note: s.note,
        dim: !main
      });
    };
    addSide(bull, true, lean === "alcista");
    addSide(bear, false, lean === "bajista");
    const toward = lean === "alcista" ? bull : lean === "bajista" ? bear : null;
    const breakout = toward?.triggerPrice != null ? { price: toward.triggerPrice, up: lean === "alcista" } : null;
    return { swings, lines, boxes, fib, breakout, poc: pointOfControl(candles), swingPct: pct, trendlines, marks };
  }
  function rsiSeries(closes, period = 14) {
    const out = new Array(closes.length).fill(null);
    if (closes.length <= period) return out;
    let g = 0, l = 0;
    for (let i = 1; i <= period; i++) {
      const d = closes[i] - closes[i - 1];
      if (d > 0) g += d;
      else l -= d;
    }
    g /= period;
    l /= period;
    out[period] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
    for (let i = period + 1; i < closes.length; i++) {
      const d = closes[i] - closes[i - 1];
      g = (g * (period - 1) + Math.max(d, 0)) / period;
      l = (l * (period - 1) + Math.max(-d, 0)) / period;
      out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
    }
    return out;
  }
  function pointOfControl(candles) {
    if (candles.length < 10) return null;
    const poc = computeVolumeProfile(candles, 24).find((b) => b.isPOC);
    return poc ? poc.priceLevel : null;
  }
  function readIndicators(candles, swings, atrPct, volumeUpShare) {
    const out = [];
    const n = candles.length;
    if (n < 30) return out;
    const price = candles[n - 1].close;
    const highs = swings.filter((s) => s.kind === "high").slice(-2);
    const lows = swings.filter((s) => s.kind === "low").slice(-2);
    if (highs.length === 2 && lows.length === 2) {
      const hh = highs[1].price > highs[0].price, hl = lows[1].price > lows[0].price;
      if (hh && hl) out.push({ key: "estructura", text: "Estructura: m\xE1ximos y m\xEDnimos cada vez m\xE1s altos", dir: 1 });
      else if (!hh && !hl) out.push({ key: "estructura", text: "Estructura: m\xE1ximos y m\xEDnimos cada vez m\xE1s bajos", dir: -1 });
      else out.push({ key: "estructura", text: hh ? "Estructura: se abre (m\xE1ximos m\xE1s altos, m\xEDnimos m\xE1s bajos)" : "Estructura: se comprime (m\xE1ximos m\xE1s bajos, m\xEDnimos m\xE1s altos)", dir: 0 });
    }
    const lastHigh = highs[highs.length - 1], lastLow = lows[lows.length - 1];
    if (lastHigh && price > lastHigh.price) out.push({ key: "ruptura", text: "El precio cerr\xF3 por encima del \xFAltimo m\xE1ximo marcado", dir: 1 });
    else if (lastLow && price < lastLow.price) out.push({ key: "ruptura", text: "El precio cerr\xF3 por debajo del \xFAltimo m\xEDnimo marcado", dir: -1 });
    const rs = rsiSeries(candles.map((c) => c.close));
    const last = swings[swings.length - 1];
    if (last?.kind === "low" && lows.length === 2) {
      const a = rs[lows[0].idx], b = rs[lows[1].idx];
      if (a != null && b != null && lows[1].price < lows[0].price && b > a + 2) out.push({ key: "divergencia", text: "Divergencia alcista de RSI: m\xEDnimo m\xE1s bajo en precio, m\xE1s alto en RSI", dir: 1 });
    } else if (last?.kind === "high" && highs.length === 2) {
      const a = rs[highs[0].idx], b = rs[highs[1].idx];
      if (a != null && b != null && highs[1].price > highs[0].price && b < a - 2) out.push({ key: "divergencia", text: "Divergencia bajista de RSI: m\xE1ximo m\xE1s alto en precio, m\xE1s bajo en RSI", dir: -1 });
    }
    if (volumeUpShare != null) {
      if (volumeUpShare >= 0.56) out.push({ key: "volumen", text: `Volumen: el ${(volumeUpShare * 100).toFixed(0)} % se negoci\xF3 en velas que subieron`, dir: 1 });
      else if (volumeUpShare <= 0.44) out.push({ key: "volumen", text: `Volumen: el ${((1 - volumeUpShare) * 100).toFixed(0)} % se negoci\xF3 en velas que bajaron`, dir: -1 });
    }
    const poc = pointOfControl(candles);
    const atrAbs = atrPct / 100 * price;
    if (poc != null && atrAbs > 0) {
      if (price > poc + atrAbs) out.push({ key: "poc", text: "El precio est\xE1 por encima de la zona con m\xE1s volumen negociado", dir: 1 });
      else if (price < poc - atrAbs) out.push({ key: "poc", text: "El precio est\xE1 por debajo de la zona con m\xE1s volumen negociado", dir: -1 });
    }
    return out;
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

  // portal/lib/evidence-e23.json
  var evidence_e23_default = {
    meta: {
      experiment: "E23",
      period: "2021-03 a 2024-06",
      holdout: "2024-07 a 2026-12 (sellado: nada pas\xF3 desarrollo)",
      costPct: 0.25,
      symbols: 10,
      timeframes: "1h y 4h",
      nTests: 19,
      passed: [],
      ranAt: "2026-12-09T10:44:15Z",
      coverage: {
        n: 72750,
        pct: 66.29,
        lo: 65.95,
        hi: 66.63
      },
      coverageFlat: {
        n: 72750,
        pct: 71.87,
        lo: 71.55,
        hi: 72.2
      },
      scoreIc: {
        n: 45259,
        ic: -0.0166,
        p: 0.9767
      }
    },
    units: {
      "A:BUY": {
        n: 3012,
        hit: 43.8,
        lo: 42.1,
        hi: 45.6,
        w: 3.37,
        l: -2.7,
        ev: -0.041,
        pf: 0.97,
        p: 0.6422,
        bh: false
      },
      "A:SELL": {
        n: 967,
        hit: 42.6,
        lo: 39.5,
        hi: 45.7,
        w: 2.56,
        l: -2.49,
        ev: -0.336,
        pf: 0.76,
        p: 0.9655,
        bh: false
      },
      "P:ABCD:bearish": {
        n: 5,
        hit: 80,
        lo: 37.6,
        hi: 96.4,
        w: 6.73,
        l: -3.23,
        ev: 4.74,
        pf: 8.34,
        p: 0.0535,
        bh: false
      },
      "P:ABCD:bullish": {
        n: 8,
        hit: 50,
        lo: 21.5,
        hi: 78.5,
        w: 2.16,
        l: -5.9,
        ev: -1.868,
        pf: 0.37,
        p: 0.8786,
        bh: false
      },
      "P:Ascending Channel:bearish": {
        n: 73,
        hit: 45.2,
        lo: 34.3,
        hi: 56.6,
        w: 7.16,
        l: -10.46,
        ev: -2.495,
        pf: 0.56,
        p: 0.9685,
        bh: false
      },
      "P:Butterfly:bearish": {
        n: 3,
        hit: 66.7,
        lo: 20.8,
        hi: 93.9,
        w: 1.53,
        l: -8.53,
        ev: -1.82,
        pf: 0.36,
        p: 0.7091,
        bh: false
      },
      "P:Butterfly:bullish": {
        n: 1,
        hit: 100,
        lo: 20.7,
        hi: 100,
        w: 1.08,
        l: 0,
        ev: 1.079,
        pf: 99,
        p: 5e-4,
        bh: false
      },
      "P:Descending Channel:bullish": {
        n: 66,
        hit: 59.1,
        lo: 47,
        hi: 70.1,
        w: 7.53,
        l: -7.93,
        ev: 1.203,
        pf: 1.37,
        p: 0.1689,
        bh: false
      },
      "P:Double Bottom:bullish": {
        n: 409,
        hit: 59.9,
        lo: 55.1,
        hi: 64.5,
        w: 3.84,
        l: -6.45,
        ev: -0.284,
        pf: 0.89,
        p: 0.7941,
        bh: false
      },
      "P:Double Top:bearish": {
        n: 1015,
        hit: 62.2,
        lo: 59.1,
        hi: 65.1,
        w: 3.59,
        l: -5.85,
        ev: 0.015,
        pf: 1.01,
        p: 0.4963,
        bh: false
      },
      "P:Falling Wedge:bullish": {
        n: 46,
        hit: 52.2,
        lo: 38.1,
        hi: 65.9,
        w: 5.11,
        l: -11,
        ev: -2.594,
        pf: 0.51,
        p: 0.925,
        bh: false
      },
      "P:Gartley:bearish": {
        n: 2,
        hit: 0,
        lo: 0,
        hi: 65.8,
        w: 0,
        l: -8.95,
        ev: -8.95,
        pf: 0,
        p: 1,
        bh: false
      },
      "P:Head & Shoulders:bearish": {
        n: 1001,
        hit: 49.4,
        lo: 46.3,
        hi: 52.4,
        w: 4.19,
        l: -4.12,
        ev: -0.02,
        pf: 0.99,
        p: 0.5417,
        bh: false
      },
      "P:Inverse Head & Shoulders:bullish": {
        n: 361,
        hit: 50.7,
        lo: 45.6,
        hi: 55.8,
        w: 3.52,
        l: -4.28,
        ev: -0.322,
        pf: 0.85,
        p: 0.8746,
        bh: false
      },
      "P:Rising Wedge:bearish": {
        n: 82,
        hit: 43.9,
        lo: 33.7,
        hi: 54.7,
        w: 5.42,
        l: -14.88,
        ev: -5.969,
        pf: 0.29,
        p: 0.9985,
        bh: false
      },
      "P:Triple Bottom:bullish": {
        n: 8703,
        hit: 58,
        lo: 57,
        hi: 59,
        w: 2.17,
        l: -3.71,
        ev: -0.299,
        pf: 0.81,
        p: 1,
        bh: false
      },
      "P:Triple Top:bearish": {
        n: 4992,
        hit: 60.2,
        lo: 58.9,
        hi: 61.6,
        w: 2.37,
        l: -3.94,
        ev: -0.139,
        pf: 0.91,
        p: 0.8916,
        bh: false
      },
      "R:down": {
        n: 14744,
        hit: 44.6,
        lo: 43.8,
        hi: 45.4,
        w: 3.71,
        l: -3.77,
        ev: -0.43,
        pf: 0.79,
        p: 0.992,
        bh: false
      },
      "R:up": {
        n: 14957,
        hit: 44.3,
        lo: 43.6,
        hi: 45.1,
        w: 4.81,
        l: -3.39,
        ev: 0.246,
        pf: 1.13,
        p: 0.0465,
        bh: false
      },
      "V:Bearish Engulfing:bearish": {
        n: 32506,
        hit: 44.2,
        lo: 43.7,
        hi: 44.7,
        w: 2.7,
        l: -2.74,
        ev: -0.339,
        pf: 0.78,
        p: 1,
        bh: false
      },
      "V:Bullish Engulfing:bullish": {
        n: 31430,
        hit: 43.5,
        lo: 43,
        hi: 44.1,
        w: 2.92,
        l: -2.55,
        ev: -0.17,
        pf: 0.88,
        p: 0.993,
        bh: false
      },
      "V:Dark Cloud Cover:bearish": {
        n: 5138,
        hit: 46.7,
        lo: 45.4,
        hi: 48.1,
        w: 2.8,
        l: -3,
        ev: -0.285,
        pf: 0.82,
        p: 0.996,
        bh: false
      },
      "V:Hammer:bullish": {
        n: 6818,
        hit: 43.2,
        lo: 42,
        hi: 44.3,
        w: 2.65,
        l: -2.44,
        ev: -0.246,
        pf: 0.82,
        p: 0.9995,
        bh: false
      },
      "V:Harami:bearish": {
        n: 22992,
        hit: 45.9,
        lo: 45.3,
        hi: 46.6,
        w: 2.46,
        l: -2.73,
        ev: -0.347,
        pf: 0.77,
        p: 1,
        bh: false
      },
      "V:Harami:bullish": {
        n: 23309,
        hit: 44.8,
        lo: 44.1,
        hi: 45.4,
        w: 2.83,
        l: -2.56,
        ev: -0.15,
        pf: 0.89,
        p: 0.98,
        bh: false
      },
      "V:Marubozu:bearish": {
        n: 2565,
        hit: 43.7,
        lo: 41.8,
        hi: 45.6,
        w: 3.02,
        l: -3.24,
        ev: -0.501,
        pf: 0.73,
        p: 0.996,
        bh: false
      },
      "V:Marubozu:bullish": {
        n: 3481,
        hit: 47.9,
        lo: 46.3,
        hi: 49.6,
        w: 3.3,
        l: -2.63,
        ev: 0.211,
        pf: 1.15,
        p: 0.043,
        bh: false
      },
      "V:Shooting Star:bearish": {
        n: 4860,
        hit: 44.5,
        lo: 43.1,
        hi: 45.9,
        w: 2.55,
        l: -2.65,
        ev: -0.34,
        pf: 0.77,
        p: 1,
        bh: false
      }
    }
  };

  // portal/lib/evidence.ts
  var MIN_N = 100;
  var E23_META = evidence_e23_default.meta;
  var UNITS = evidence_e23_default.units;
  function statusOf(s) {
    if (!s) return "sin_medir";
    if (!(s.n >= MIN_N)) return "insuficiente";
    if (s.bh && s.ev > 0 && s.pf > 1) return s.holdout ? "validada" : "preliminar";
    return "sin_borde";
  }
  function unitStats(unit) {
    return UNITS[unit] ?? null;
  }
  function projectionDirectionHasEdge(direction) {
    if (direction === "flat") return false;
    const st = statusOf(unitStats(`R:${direction}`));
    return st === "validada" || st === "preliminar";
  }
  function inMeasuredScope(symbol, timeframe) {
    return /\/USDT$/.test(symbol) && (timeframe === "1h" || timeframe === "4h");
  }
  var chartUnit = (nameEn, bias) => `P:${nameEn}:${bias}`;
  var candleUnit = (nameEn, bias) => `V:${nameEn}:${bias}`;
  function verdictFrom(findings) {
    const valid = findings.filter((f) => f.status === "validada" && f.bias !== "neutral");
    if (valid.length > 0) {
      const longs = valid.filter((f) => f.bias === "bullish").length;
      const shorts = valid.length - longs;
      if (longs > 0 && shorts > 0) return { verdict: "OBSERVAR", side: null };
      return { verdict: "SE\xD1AL", side: longs > 0 ? "long" : "short" };
    }
    if (findings.some((f) => f.status === "preliminar")) return { verdict: "OBSERVAR", side: null };
    return { verdict: "SIN_SE\xD1AL", side: null };
  }

  // portal/lib/analyzer.ts
  function trendOf(closes) {
    const n = closes.length;
    if (n < 50) return "lateral";
    const price = closes[n - 1];
    const at = (period) => computeEMA(closes, period)[n - 1];
    const e20 = at(20), e50 = at(50), e200 = at(200) ?? price;
    if (e20 == null || e50 == null) return "lateral";
    if (price > e50 && e20 > e50 && e50 > e200) return "alcista";
    if (price < e50 && e20 < e50 && e50 < e200) return "bajista";
    return "lateral";
  }
  var TF_NAME = { "1m": "1 minuto", "5m": "5 minutos", "15m": "15 minutos", "1h": "1 hora", "4h": "4 horas", "1d": "diario", "1w": "semanal", "1M": "mensual" };
  var tfName = (tf) => TF_NAME[tf] ?? tf;
  var LEAN_THRESHOLD = 3;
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
  var FRESH_BARS = 30;
  var CANDLE_BARS = 1;
  var MAX_CHART_FINDINGS = 6;
  var fmtLevel = (v) => v.toLocaleString("en", { maximumSignificantDigits: 6 });
  function analyzeMarket(candles, symbol, timeframe, higher = []) {
    const n = candles.length;
    const price = n > 0 ? candles[n - 1].close : 0;
    const closes = candles.map((c) => c.close);
    const last = (arr) => arr[n - 1] ?? price;
    const ema20 = last(computeEMA(closes, 20));
    const ema50 = last(computeEMA(closes, 50));
    const ema200 = last(computeEMA(closes, 200));
    let trend = "lateral";
    let trendText = "Lateral: las medias est\xE1n cruzadas.";
    if (price > ema50 && ema20 > ema50 && ema50 > ema200) {
      trend = "alcista";
      trendText = "Alcista: precio sobre las medias de 50 y 200, medias ordenadas hacia arriba.";
    } else if (price < ema50 && ema20 < ema50 && ema50 < ema200) {
      trend = "bajista";
      trendText = "Bajista: precio bajo las medias de 50 y 200, medias ordenadas hacia abajo.";
    }
    const rsiVal = rsi(closes, 14);
    const atrVal = atr(candles, 14);
    const atrPct = price > 0 ? atrVal / price * 100 : 0;
    const recentVol = n >= 21 ? candles[n - 1].volume ?? 0 : 0;
    const avgVol = n >= 21 ? candles.slice(-21, -1).reduce((s, c) => s + (c.volume ?? 0), 0) / 20 : 0;
    const volumeRatio = avgVol > 0 ? recentVol / avgVol : 1;
    const levels = detectLevels(candles, 5, 5e-3, 2, 8);
    const support = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price)[0] ?? null;
    const resistance = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price)[0] ?? null;
    const proj = n >= 20 ? computeProjection(candles, 20, 60) : null;
    const withTrend = proj ? projectionDirectionHasEdge(proj.direction) : false;
    const range2 = proj ? withTrend ? { horizon: proj.horizon, lower: proj.endLower, upper: proj.endUpper, measuredCoveragePct: E23_META.coverage?.pct ?? null } : { horizon: proj.horizon, lower: proj.endFlatLower, upper: proj.endFlatUpper, measuredCoveragePct: E23_META.coverageFlat?.pct ?? null } : null;
    const findings = [];
    if (n >= 25) {
      const active = listPatterns(detectChartPatterns(candles, 40), candles, FRESH_BARS).filter((x) => x.phase !== "pasado").slice(0, MAX_CHART_FINDINGS);
      for (const { p, phase } of active) {
        const unit = chartUnit(p.nameEn, p.bias);
        const stats = unitStats(unit);
        findings.push({
          id: `${unit}:${p.lines[0]?.points[0]?.time ?? ""}:${p.entry ?? ""}`,
          kind: "chart",
          name: p.name,
          bias: p.bias,
          state: p.status === "confirmed" ? "confirmado" : "en formaci\xF3n",
          phase,
          unit,
          stats,
          status: statusOf(stats),
          pattern: p
        });
      }
    }
    if (n >= 10) {
      const seen = /* @__PURE__ */ new Set();
      for (const cp of detectCandlePatterns(candles, CANDLE_BARS).filter((c) => c.strength >= 2).reverse()) {
        const unit = candleUnit(cp.nameEn, cp.bias);
        if (seen.has(unit)) continue;
        seen.add(unit);
        const stats = unitStats(unit);
        findings.push({
          id: `${unit}:${cp.time}`,
          kind: "candle",
          name: cp.name,
          bias: cp.bias,
          state: "confirmado",
          unit,
          stats,
          status: statusOf(stats)
        });
      }
    }
    const { verdict, side } = verdictFrom(findings);
    let headline;
    let explanation;
    if (verdict === "SE\xD1AL") {
      headline = side === "long" ? "Se\xF1al de compra" : "Se\xF1al de venta";
      explanation = "Hay un patr\xF3n activo cuya ventaja despu\xE9s de costos fue validada. Mir\xE1 su estad\xEDstica abajo antes de decidir.";
    } else if (verdict === "OBSERVAR") {
      headline = "Para observar";
      explanation = "Hay algo activo con ventaja preliminar o se\xF1ales validadas que se contradicen. No alcanza para operar.";
    } else {
      headline = "Sin se\xF1al";
      explanation = findings.length > 0 ? "Nada de lo que se ve en el gr\xE1fico tiene ventaja medida despu\xE9s de costos. No hay motivo medido para operar." : "No hay ning\xFAn patr\xF3n vigente. No hay motivo medido para operar.";
    }
    const reasons = [];
    let trendlines = [];
    const dirOf = (t) => t === "alcista" ? 1 : t === "bajista" ? -1 : 0;
    reasons.push({ text: `Tendencia en ${tfName(timeframe)}: ${trend}`, dir: dirOf(trend) });
    const higherOut = [];
    for (const h of higher) {
      if (h.timeframe === timeframe || h.candles.length < 50) continue;
      const t = trendOf(h.candles.map((c) => c.close));
      higherOut.push({ timeframe: h.timeframe, trend: t, bars: h.candles.length });
      reasons.push({ text: `Tendencia en ${tfName(h.timeframe)}: ${t}`, dir: dirOf(t) });
    }
    if (proj) {
      const d = proj.direction === "up" ? 1 : proj.direction === "down" ? -1 : 0;
      reasons.push({
        text: d === 0 ? `\xDAltimas ${proj.lookback} velas: sin direcci\xF3n clara` : `\xDAltimas ${proj.lookback} velas: pendiente ${d > 0 ? "hacia arriba" : "hacia abajo"} (${proj.strength})`,
        dir: d
      });
    }
    if (n >= 30) {
      const sw = analysisSwings(candles, atrPct).swings;
      for (const r of readIndicators(candles, sw, atrPct, proj?.volumeUpShare ?? null)) reasons.push({ text: r.text, dir: r.dir });
      trendlines = readTrendlines(candles, sw, atrPct, proj?.horizon ?? 20);
      for (const r of trendlineReasons(trendlines)) reasons.push(r);
    }
    const chartFindings = findings.filter((f) => f.kind === "chart");
    let patternPush = 0;
    for (const f of chartFindings) patternPush += f.bias === "bullish" ? 1 : -1;
    patternPush = Math.max(-2, Math.min(2, patternPush));
    if (chartFindings.length > 0) {
      const ups = chartFindings.filter((f) => f.bias === "bullish").length;
      const downs = chartFindings.length - ups;
      reasons.push({
        text: `Patrones activos: ${ups} alcista${ups === 1 ? "" : "s"}, ${downs} bajista${downs === 1 ? "" : "s"}`,
        dir: patternPush > 0 ? 1 : patternPush < 0 ? -1 : 0
      });
    }
    const score = reasons.slice(0, chartFindings.length > 0 ? -1 : void 0).reduce((acc, r) => acc + r.dir, 0) + patternPush;
    const lean = score >= LEAN_THRESHOLD ? "alcista" : score <= -LEAN_THRESHOLD ? "bajista" : "neutral";
    const scenarios = [];
    let bullS = null, bearS = null;
    let bullEv = null, bearEv = null;
    if (proj && price > 0) {
      const flatLo = proj.endFlatLower, flatHi = proj.endFlatUpper;
      const cov = E23_META.coverageFlat?.pct ?? null;
      const outside = cov != null ? 100 - cov : null;
      const resAbove = levels.filter((l) => l.kind === "resistance" && l.price > price).sort((a, b) => a.price - b.price);
      const supBelow = levels.filter((l) => l.kind === "support" && l.price < price).sort((a, b) => b.price - a.price);
      scenarios.push({
        key: "base",
        title: "Base: sigue dentro del rango",
        trigger: `El precio no sale del rango en las pr\xF3ximas ${proj.horizon} velas.`,
        triggerPrice: null,
        target: null,
        targetSource: `Rango por volatilidad reciente: ${fmtLevel(flatLo)} a ${fmtLevel(flatHi)}.`,
        measuredPct: cov,
        measuredText: cov != null ? `Medido: el precio termin\xF3 dentro de una banda as\xED el ${cov.toFixed(0)} % de las veces.` : "Sin medici\xF3n de esta banda."
      });
      const side2 = (up) => {
        const pat = chartFindings.filter((f) => f.bias === (up ? "bullish" : "bearish") && f.pattern?.target != null && (up ? f.pattern.target > price : f.pattern.target < price) && Math.abs(f.pattern.target - price) <= 3 * Math.abs((up ? flatHi : flatLo) - price)).sort((a, b) => Math.abs(a.pattern.target - price) - Math.abs(b.pattern.target - price))[0];
        const lvl = up ? resAbove : supBelow;
        const band = up ? flatHi : flatLo;
        const pEntry = pat?.pattern?.entry ?? null;
        const held = pat != null && pat.pattern.status === "confirmed" && pEntry != null && (up ? pEntry <= price : pEntry >= price);
        const pending = pat != null && !held && pEntry != null && (up ? pEntry > price && pEntry < pat.pattern.target : pEntry < price && pEntry > pat.pattern.target);
        const levelTrigger = lvl[0]?.price ?? band;
        const triggerPrice = held || pending ? pEntry : levelTrigger;
        const usePat = pat != null && (held || pending || (up ? pat.pattern.target > triggerPrice : pat.pattern.target < triggerPrice));
        let target, targetSource;
        if (pat && usePat) {
          target = pat.pattern.target;
          targetSource = `Objetivo del patr\xF3n ${pat.name}.`;
        } else if (lvl[1]) {
          target = lvl[1].price;
          targetSource = up ? "Siguiente resistencia." : "Siguiente soporte.";
        } else {
          const beyond = up ? Math.max(band, triggerPrice) : Math.min(band, triggerPrice);
          target = beyond === triggerPrice ? triggerPrice * (up ? 1 + atrPct / 100 * 3 : 1 - atrPct / 100 * 3) : beyond;
          targetSource = beyond === triggerPrice ? "Tres veces el movimiento t\xEDpico de una vela m\xE1s all\xE1 del nivel." : "Borde del rango esperado.";
        }
        const st = pat && usePat && pat.stats && pat.stats.n >= 100 ? pat.stats : null;
        if (up) bullEv = st ? st.ev : null;
        else bearEv = st ? st.ev : null;
        return {
          key: up ? "alcista" : "bajista",
          title: up ? "Alcista: rompe hacia arriba" : "Bajista: rompe hacia abajo",
          trigger: held ? `El precio se mantiene ${up ? "por encima" : "por debajo"} de ${fmtLevel(triggerPrice)}, la ruptura de ${pat.name}.` : `Una vela cierra ${up ? "por encima" : "por debajo"} de ${fmtLevel(triggerPrice)}.`,
          triggerPrice,
          target,
          targetSource,
          measuredPct: st ? st.hit : null,
          measuredText: st ? `Medido para ${pat.name}: acert\xF3 el ${st.hit.toFixed(0)} % de ${st.n} casos, pero deja ${st.ev > 0 ? "+" : "\u2212"}${Math.abs(st.ev).toFixed(2).replace(".", ",")} % por operaci\xF3n despu\xE9s de costos.` : outside != null ? `Sin medici\xF3n propia. El precio termin\xF3 fuera de la banda el ${outside.toFixed(0)} % de las veces, sumando arriba y abajo.` : "Sin medici\xF3n."
        };
      };
      bullS = side2(true);
      bearS = side2(false);
      scenarios.push(bullS, bearS);
    }
    const shortNote = (sc, evNet) => sc.measuredPct != null && evNet != null ? `medido: acierta ${sc.measuredPct.toFixed(0)} %, deja ${evNet > 0 ? "+" : "\u2212"}${Math.abs(evNet).toFixed(2).replace(".", ",")} %` : "sin validar";
    const drawing = buildDrawing({
      candles,
      price,
      atrPct,
      levels,
      horizon: proj?.horizon ?? 20,
      lean,
      trendlines,
      bull: bullS ? { triggerPrice: bullS.triggerPrice, target: bullS.target, note: shortNote(bullS, bullEv) } : null,
      bear: bearS ? { triggerPrice: bearS.triggerPrice, target: bearS.target, note: shortNote(bearS, bearEv) } : null
    });
    if (verdict === "SIN_SE\xD1AL") {
      headline = lean === "neutral" ? "Proyecci\xF3n: lateral" : `Proyecci\xF3n: sesgo ${lean}`;
      explanation = "Lectura del gr\xE1fico, sus temporalidades y sus patrones. Estas lecturas no mostraron ventaja medida despu\xE9s de costos: sirven para orientarse, no como se\xF1al para operar.";
    }
    const outlook = { lean, score, reasons, higher: higherOut, scenarios, validated: false };
    return {
      timestamp: (/* @__PURE__ */ new Date()).toISOString(),
      symbol,
      timeframe,
      price,
      verdict,
      side,
      headline,
      explanation,
      inScope: inMeasuredScope(symbol, timeframe),
      context: { trend, trendText, rsi: rsiVal, atrPct, volumeRatio, support, resistance, range: range2 },
      findings,
      outlook,
      drawing
    };
  }

  // research/e24/e24.ts
  var E = {};
  E.SYMS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX", "LTC"];
  E.DL_FROM = Date.UTC(2020, 9, 1);
  E.DEV_FROM = Date.UTC(2021, 2, 1);
  E.DEV_END = Date.UTC(2024, 6, 1);
  E.COST = 25e-4;
  E.W = 500;
  E.HZ = 20;
  E.STEP = 20;
  E.MIN_N = 100;
  E.REPS = 2e3;
  E.Q = 0.05;
  E.TF_SEC = { "1h": 3600, "4h": 14400 };
  E.HIGHER = ["1d", "1w", "1M"];
  E.MOTIVES = [
    "tendencia propia",
    "tendencia diaria",
    "tendencia semanal",
    "tendencia mensual",
    "pendiente 60 velas",
    "estructura de giros",
    "ruptura del \xFAltimo giro",
    "divergencia RSI",
    "reparto de volumen",
    "posici\xF3n vs m\xE1s negociado",
    "empuje de patrones",
    "l\xEDneas de tendencia"
  ];
  E.data = {};
  E.higher = {};
  E.recs = [];
  E.status = {};
  E.holdoutAccess = [];
  E.fetchKlines = async function(sym, interval, from, to) {
    if (to > E.DEV_END) throw new Error("holdout sellado: no se descarga nada posterior a " + new Date(E.DEV_END).toISOString());
    const out = [];
    let s = from;
    while (s < to) {
      let r, tries = 0;
      while (true) {
        try {
          r = await fetch(`${E.BASE || ""}/api/v3/klines?symbol=${sym}USDT&interval=${interval}&startTime=${s}&endTime=${to - 1}&limit=1000`);
          if (r.status === 200) break;
        } catch (e) {
        }
        if (++tries > 6) throw new Error("fetch fail " + sym + " " + interval);
        await new Promise((z) => setTimeout(z, 2e3 * tries));
      }
      const k = await r.json();
      if (!k.length) break;
      for (const x of k) if (x[6] < to) out.push(x);
      s = k[k.length - 1][6] + 1;
      if (k.length < 1e3) break;
    }
    return out;
  };
  E.download = async function() {
    E.status = { dl: 0, err: [], dlOk: false };
    await Promise.all(E.SYMS.map(async (s) => {
      try {
        const h1 = await E.fetchKlines(s, "1h", E.DL_FROM, E.DEV_END);
        E.data[s] = h1.map((x) => ({ time: x[0] / 1e3, open: +x[1], high: +x[2], low: +x[3], close: +x[4], volume: +x[5] }));
        E.higher[s] = {};
        for (const h of E.HIGHER) {
          const k = await E.fetchKlines(s, h, Date.UTC(2017, 0, 1), E.DEV_END);
          E.higher[s][h] = k.map((x) => ({ close: +x[4], closeMs: x[6] + 1 }));
        }
      } catch (e) {
        E.status.err.push(String(e));
      }
      E.status.dl++;
    }));
    E.status.dlOk = E.status.err.length === 0;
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
  var TF_LABEL = { "1h": "1 hora", "4h": "4 horas" };
  E.motiveSigns = function(reasons, tf) {
    const m = new Array(12).fill(0);
    const lines = [];
    for (const r of reasons) {
      const t = r.text;
      if (t.startsWith(`Tendencia en ${TF_LABEL[tf]}`)) m[0] = r.dir;
      else if (t.startsWith("Tendencia en diario")) m[1] = r.dir;
      else if (t.startsWith("Tendencia en semanal")) m[2] = r.dir;
      else if (t.startsWith("Tendencia en mensual")) m[3] = r.dir;
      else if (t.startsWith("\xDAltimas ")) m[4] = r.dir;
      else if (t.startsWith("Estructura:")) m[5] = r.dir;
      else if (t.startsWith("El precio cerr\xF3 por")) m[6] = r.dir;
      else if (t.startsWith("Divergencia")) m[7] = r.dir;
      else if (t.startsWith("Volumen:")) m[8] = r.dir;
      else if (t.startsWith("El precio est\xE1 por")) m[9] = r.dir;
      else if (t.startsWith("Patrones activos")) m[10] = r.dir;
      else if (t.startsWith("L\xEDnea de")) lines.push(r.dir);
    }
    const pos = lines.some((d) => d > 0), neg = lines.some((d) => d < 0);
    m[11] = pos && neg ? 0 : pos ? 1 : neg ? -1 : 0;
    return m;
  };
  E.scenarioTrade = function(cs, i, up, trigger, target, atrAbs) {
    let j = -1;
    for (let k = i + 1; k <= i + E.HZ && k < cs.length; k++) if (up ? cs[k].close > trigger : cs[k].close < trigger) {
      j = k;
      break;
    }
    if (j < 0) return null;
    const e = j + 1, last = j + E.HZ;
    if (last >= cs.length) return null;
    const entry = cs[e].open;
    const stop = up ? trigger - atrAbs : trigger + atrAbs;
    let exit = cs[last].close;
    for (let k = e; k <= last; k++) {
      const hitStop = up ? cs[k].low <= stop : cs[k].high >= stop;
      const hitTarget = up ? cs[k].high >= target : cs[k].low <= target;
      if (hitStop) {
        exit = stop;
        break;
      }
      if (hitTarget) {
        exit = target;
        break;
      }
    }
    const gross = up ? exit / entry - 1 : 1 - exit / entry;
    return gross - E.COST;
  };
  E.evalAt = function(sym, tf, cs, i, higher) {
    if (i < E.W - 1 || i + E.HZ >= cs.length) return null;
    const win = cs.slice(i - E.W + 1, i + 1);
    const closeMs = (cs[i].time + E.TF_SEC[tf]) * 1e3;
    const hi = E.HIGHER.map((h) => {
      const all = higher[h] || [];
      let n = all.length;
      while (n > 0 && all[n - 1].closeMs > closeMs) n--;
      return { timeframe: h, candles: all.slice(Math.max(0, n - 260), n) };
    });
    const a = analyzeMarket(win, `${sym}/USDT`, tf, hi);
    const r = cs[i + E.HZ].close / cs[i + 1].open - 1;
    const rec = {
      sym,
      tf,
      t: cs[i].time,
      day: Math.floor(closeMs / 864e5),
      r,
      m: E.motiveSigns(a.outlook.reasons, tf),
      lean: a.outlook.lean === "alcista" ? 1 : a.outlook.lean === "bajista" ? -1 : 0,
      h3: [],
      h4: [],
      h5: []
    };
    const atrAbs = atr(win, 14);
    for (const sc of a.outlook.scenarios) {
      if (sc.key === "base" || sc.triggerPrice == null || sc.target == null || sc.trigger.includes("se mantiene")) continue;
      const net = E.scenarioTrade(cs, i, sc.key === "alcista", sc.triggerPrice, sc.target, atrAbs);
      if (net != null) rec.h3.push(net);
    }
    for (const tl of a.drawing.trendlines) {
      const sup = tl.role === "soporte";
      if (tl.state === "ruptura" || tl.state === "retesteo") rec.h4.push([tl.state === "retesteo" ? 1 : 0, sup ? -r : r]);
      else if (tl.state === "vigente") rec.h5.push([tl.touches.length, sup ? r : -r]);
    }
    return rec;
  };
  E.runSeries = function(sym, tf, cs, higher, i0, budgetMs) {
    const t0 = Date.now();
    let i = i0 ?? -1;
    if (i < 0) {
      i = E.W - 1;
      while (i < cs.length && cs[i].time * 1e3 < E.DEV_FROM) i++;
    }
    for (; i + E.HZ < cs.length; i += E.STEP) {
      if ((cs[i + E.HZ].time + E.TF_SEC[tf]) * 1e3 > E.DEV_END) break;
      const rec = E.evalAt(sym, tf, cs, i, higher);
      if (rec) E.recs.push(rec);
      if (budgetMs && Date.now() - t0 > budgetMs) return { next: i + E.STEP, done: false };
    }
    return { next: i, done: true };
  };
  E.run = async function() {
    E.recs = [];
    E.status.run = { done: 0, total: E.SYMS.length * 2, n: 0, ok: false, t0: Date.now() };
    for (const s of E.SYMS) {
      const h1 = E.data[s];
      for (const tf of ["1h", "4h"]) {
        const cs = tf === "1h" ? h1 : E.agg4h(h1);
        let st = { next: -1, done: false };
        while (!st.done) {
          st = E.runSeries(s, tf, cs, E.higher[s] || {}, st.next, 3e3);
          E.status.run.n = E.recs.length;
          await new Promise((z) => setTimeout(z, 0));
        }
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
  E.spearmanW = function(x, y, w, ordX, ordY) {
    const n = x.length;
    const rx = new Float64Array(n), ry = new Float64Array(n);
    const fill = (v, ord, out) => {
      let cum = 0, a = 0;
      while (a < n) {
        let b = a, c = w[ord[a]];
        while (b + 1 < n && v[ord[b + 1]] === v[ord[a]]) {
          b++;
          c += w[ord[b]];
        }
        const rk = cum + (c + 1) / 2;
        for (let k = a; k <= b; k++) out[ord[k]] = rk;
        cum += c;
        a = b + 1;
      }
    };
    fill(x, ordX, rx);
    fill(y, ordY, ry);
    let sw = 0, mx = 0, my = 0;
    for (let i = 0; i < n; i++) {
      sw += w[i];
      mx += w[i] * rx[i];
      my += w[i] * ry[i];
    }
    if (!sw) return 0;
    mx /= sw;
    my /= sw;
    let sxy = 0, sxx = 0, syy = 0;
    for (let i = 0; i < n; i++) {
      const dx = rx[i] - mx, dy = ry[i] - my;
      sxy += w[i] * dx * dy;
      sxx += w[i] * dx * dx;
      syy += w[i] * dy * dy;
    }
    return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : 0;
  };
  var order = (v) => v.map((_, i) => i).sort((a, b) => v[a] - v[b]);
  E.bootP = function(days, stat, seed = 24) {
    const uniq = Array.from(new Set(days));
    const D = uniq.length;
    if (D < 2) return 1;
    const pos = /* @__PURE__ */ new Map();
    uniq.forEach((d, k) => pos.set(d, k));
    const di = days.map((d) => pos.get(d));
    const R = rng(seed);
    const cnt = new Int32Array(D);
    const w = new Array(days.length);
    let le = 0;
    for (let b = 0; b < E.REPS; b++) {
      cnt.fill(0);
      for (let k = 0; k < D; k++) cnt[Math.floor(R() * D)]++;
      for (let i = 0; i < di.length; i++) w[i] = cnt[di[i]];
      if (stat(w) <= 0) le++;
    }
    return (le + 1) / (E.REPS + 1);
  };
  var wmean = (v, w) => {
    let s = 0, sw = 0;
    for (let i = 0; i < v.length; i++) {
      s += w[i] * v[i];
      sw += w[i];
    }
    return sw ? s / sw : 0;
  };
  var ones = (n) => new Array(n).fill(1);
  function pf(v) {
    let g = 0, l = 0;
    for (const x of v) {
      if (x > 0) g += x;
      else l -= x;
    }
    return l > 0 ? g / l : g > 0 ? 99 : 0;
  }
  E.tests = function(recs) {
    var _a;
    const rows = [];
    for (let k = 0; k < 12; k++) {
      const sel = recs.filter((r) => r.m[k] !== 0);
      const x = sel.map((r) => r.m[k]), y = sel.map((r) => r.r), d = sel.map((r) => r.day);
      const row = { id: `H1.${k + 1}`, name: E.MOTIVES[k], kind: "ic", n: sel.length };
      if (sel.length >= E.MIN_N) {
        const ox = order(x), oy = order(y);
        row.stat = E.spearmanW(x, y, ones(sel.length), ox, oy);
        row.p = E.bootP(d, (w) => E.spearmanW(x, y, w, ox, oy), 100 + k);
        const tr = sel.map((r) => r.m[k] * r.r - E.COST);
        row.ev = wmean(tr, ones(tr.length)) * 100;
        row.pf = pf(tr);
        row.hit = 100 * sel.filter((r) => r.m[k] * r.r > 0).length / sel.length;
        row.up = x.filter((v) => v > 0).length;
      }
      rows.push(row);
    }
    {
      const sel = recs.filter((r) => r.lean !== 0);
      const tr = sel.map((r) => r.lean * r.r - E.COST), d = sel.map((r) => r.day);
      const row = { id: "H2", name: "lectura completa (lean)", kind: "ev", n: sel.length };
      if (sel.length >= E.MIN_N) {
        row.stat = wmean(tr, ones(tr.length)) * 100;
        row.ev = row.stat;
        row.pf = pf(tr);
        row.hit = 100 * tr.filter((v) => v > 0).length / tr.length;
        row.p = E.bootP(d, (w) => wmean(tr, w), 200);
        row.up = sel.filter((r) => r.lean > 0).length;
      }
      rows.push(row);
    }
    {
      const tr = [], d = [];
      for (const r of recs) for (const v of r.h3) {
        tr.push(v);
        d.push(r.day);
      }
      const row = { id: "H3", name: "escenario activado hasta objetivo", kind: "ev", n: tr.length };
      if (tr.length >= E.MIN_N) {
        row.stat = wmean(tr, ones(tr.length)) * 100;
        row.ev = row.stat;
        row.pf = pf(tr);
        row.hit = 100 * tr.filter((v) => v > 0).length / tr.length;
        row.p = E.bootP(d, (w) => wmean(tr, w), 300);
      }
      rows.push(row);
    }
    {
      const g = [], v = [], d = [];
      for (const r of recs) for (const [grp, sr] of r.h4) {
        g.push(grp);
        v.push(sr);
        d.push(r.day);
      }
      const n1 = g.filter((x) => x === 1).length, n0 = g.length - n1;
      const diff = (w) => {
        let s1 = 0, w1 = 0, s0 = 0, w0 = 0;
        for (let i = 0; i < g.length; i++) {
          if (g[i] === 1) {
            s1 += w[i] * v[i];
            w1 += w[i];
          } else {
            s0 += w[i] * v[i];
            w0 += w[i];
          }
        }
        return w1 && w0 ? s1 / w1 - s0 / w0 : 0;
      };
      const row = { id: "H4", name: "retesteo vs ruptura sola", kind: "diff", n: g.length, nRetest: n1, nBreak: n0 };
      if (n1 >= E.MIN_N && n0 >= E.MIN_N) {
        row.stat = diff(ones(g.length)) * 100;
        row.mRetest = 100 * wmean(v.filter((_, i) => g[i] === 1), ones(n1));
        row.mBreak = 100 * wmean(v.filter((_, i) => g[i] === 0), ones(n0));
        row.p = E.bootP(d, diff, 400);
      }
      rows.push(row);
    }
    {
      const x = [], y = [], d = [];
      for (const r of recs) for (const [t, sr] of r.h5) {
        x.push(t);
        y.push(sr);
        d.push(r.day);
      }
      const row = { id: "H5", name: "m\xE1s toques, l\xEDnea m\xE1s fuerte", kind: "ic", n: x.length };
      if (x.length >= E.MIN_N) {
        const ox = order(x), oy = order(y);
        row.stat = E.spearmanW(x, y, ones(x.length), ox, oy);
        row.p = E.bootP(d, (w) => E.spearmanW(x, y, w, ox, oy), 500);
        row.mean = 100 * wmean(y, ones(y.length));
        const byT = {};
        for (let i = 0; i < x.length; i++) (byT[_a = x[i] >= 4 ? "4+" : String(x[i])] || (byT[_a] = [])).push(y[i]);
        row.byTouches = Object.fromEntries(Object.entries(byT).map(([k, a]) => [k, { n: a.length, m: +(100 * wmean(a, ones(a.length))).toFixed(3) }]));
      }
      rows.push(row);
    }
    const m = rows.length;
    const withP = rows.filter((r) => r.p != null).sort((a, b) => a.p - b.p);
    let kMax = 0;
    withP.forEach((r, idx) => {
      if (r.p <= E.Q * (idx + 1) / m) kMax = idx + 1;
    });
    withP.forEach((r, idx) => {
      r.bh = idx < kMax && r.stat > 0 && (r.kind !== "ev" || r.pf > 1);
    });
    for (const r of rows) if (r.p == null) {
      r.bh = false;
      r.insuf = true;
    }
    return { m, rows, bhThreshold: kMax ? E.Q * kMax / m : E.Q / m };
  };
  E.summary = function() {
    const s = E.tests(E.recs);
    const by = (f) => {
      const o = {};
      for (const r of E.recs) o[f(r)] = (o[f(r)] || 0) + 1;
      return o;
    };
    E._sum = {
      ...s,
      n: E.recs.length,
      byTf: by((r) => r.tf),
      bySym: by((r) => r.sym),
      leans: by((r) => String(r.lean)),
      period: [new Date(E.DEV_FROM).toISOString().slice(0, 10), new Date(E.DEV_END).toISOString().slice(0, 10)],
      holdoutAccess: E.holdoutAccess,
      ranAt: (/* @__PURE__ */ new Date()).toISOString()
    };
    return E._sum;
  };
  globalThis.E24 = E;
  var e24_default = E;
})();

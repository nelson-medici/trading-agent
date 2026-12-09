"use client";
import { useEffect, useRef, useState, forwardRef, useImperativeHandle } from "react";
import {
  createChart,
  ColorType,
  CrosshairMode,
  LineStyle,
  IChartApi,
  ISeriesApi,
  UTCTimestamp,
  Time,
} from "lightweight-charts";

export interface Candle {
  time: number | string;  // ISO or epoch seconds
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

export interface Marker {
  time: number | string;
  position: "aboveBar" | "belowBar" | "inBar";
  color: string;
  shape: "arrowUp" | "arrowDown" | "circle" | "square";
  text?: string;
}

export interface EmaOverlay {
  period: number;
  color: string;
  values: { time: number | string; value: number }[];
}

export interface HorizontalLine {
  price: number;
  color: string;
  title: string;
  lineStyle?: LineStyle;
  /** Muestra el título como etiqueta sobre el eje de precios. */
  axisLabel?: boolean;
}

export interface TrendLine {
  points: { time: number | string; value: number }[];
  color: string;
  lineWidth?: number;
  lineStyle?: LineStyle;
  title?: string;
}

export interface PatternZone {
  id?: string;              // unique identifier for selection
  name: string;
  color: string;           // background color
  fromTime: number | string;
  toTime: number | string;
}

/** Caja de precio (zona de soporte, resistencia u objetivo). Se dibuja sobre el gráfico. */
export interface ChartBox {
  id: string;
  fromTime: number | string;
  toTime: number | string | null;   // null = hasta el borde derecho
  top: number;
  bottom: number;
  color: string;
  label: string;
  note?: string;
  dim?: boolean;
}

/** Texto anclado a una vela y un precio (letras de los giros). */
export interface ChartLabel {
  id: string;
  time: number | string;
  price: number;
  text: string;
  color: string;
  above: boolean;
  /** Centrado justo sobre el punto (círculo de un toque). */
  center?: boolean;
  /** Texto chico (eventos de la línea). */
  small?: boolean;
}

interface Props {
  boxes?: ChartBox[];
  labels?: ChartLabel[];
  candles: Candle[];
  emas?: EmaOverlay[];
  markers?: Marker[];
  horizontalLines?: HorizontalLine[];
  trendLines?: TrendLine[];
  patternZones?: PatternZone[];
  selectedZoneId?: string | null;        // which zone is selected
  onZoneSelect?: (id: string | null) => void;  // callback when zone clicked
  height?: number;
}

function toTime(t: number | string): UTCTimestamp {
  if (typeof t === "number") return t as UTCTimestamp;
  // ISO string → epoch seconds
  return Math.floor(new Date(t).getTime() / 1000) as UTCTimestamp;
}

export interface ChartHandle {
  /** Returns the indices [from, to] of candles currently visible on screen */
  getVisibleRange: () => { from: number; to: number } | null;
}

const NO_BOXES: ChartBox[] = [];
const NO_LABELS: ChartLabel[] = [];

const CandlestickChartComponent = forwardRef<ChartHandle, Props>(function CandlestickChartInner(
  { candles, emas = [], markers = [], horizontalLines = [], trendLines = [], patternZones = [], selectedZoneId = null, onZoneSelect, height = 480, boxes = NO_BOXES, labels = NO_LABELS },
  ref,
) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const emaSeriesRef = useRef<Map<number, ISeriesApi<"Line">>>(new Map());
  const trendLineSeriesRef = useRef<ISeriesApi<"Line">[]>([]);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const priceLinesRef = useRef<any[]>([]);
  const prevCandleCountRef = useRef(0);

  useImperativeHandle(ref, () => ({
    getVisibleRange() {
      if (!chartRef.current || candles.length === 0) return null;
      const lr = chartRef.current.timeScale().getVisibleLogicalRange();
      if (!lr) return null;
      const from = Math.max(0, Math.floor(lr.from));
      const to = Math.min(candles.length - 1, Math.ceil(lr.to));
      return { from, to };
    },
  }), [candles]);

  // Init
  useEffect(() => {
    if (!containerRef.current) return;

    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#09090b" },
        textColor: "#71717a",
        fontFamily: "'JetBrains Mono', ui-monospace, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#18181b", style: LineStyle.Dotted },
        horzLines: { color: "#18181b", style: LineStyle.Dotted },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: "#52525b", width: 1, style: LineStyle.Dashed },
        horzLine: { color: "#52525b", width: 1, style: LineStyle.Dashed },
      },
      rightPriceScale: {
        borderColor: "#27272a",
        scaleMargins: { top: 0.1, bottom: 0.25 },
      },
      timeScale: {
        borderColor: "#27272a",
        timeVisible: true,
        secondsVisible: false,
      },
      autoSize: true,
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#2fb882",
      downColor: "#f94a61",
      borderUpColor: "#2fb882",
      borderDownColor: "#f94a61",
      wickUpColor: "#2fb882",
      wickDownColor: "#f94a61",
    });

    const volumeSeries = chart.addHistogramSeries({
      color: "#52525b",
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;

    return () => {
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      emaSeriesRef.current.clear();
      priceLinesRef.current = [];
    };
  }, []);

  // Update candles
  useEffect(() => {
    if (!candleSeriesRef.current || !volumeSeriesRef.current || candles.length === 0) return;

    const candleData = candles.map((c) => ({
      time: toTime(c.time),
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    candleSeriesRef.current.setData(candleData);

    const volumeData = candles.map((c) => ({
      time: toTime(c.time),
      value: c.volume ?? 0,
      color: c.close >= c.open ? "#2fb88220" : "#f94a6120",
    }));
    volumeSeriesRef.current.setData(volumeData);

    // fitContent only on first load or when dataset significantly changes
    // (symbol/timeframe change = very different count or first candle time)
    // Don't reset zoom on periodic data refresh (same candles, maybe +1 new)
    const countDiff = Math.abs(candles.length - prevCandleCountRef.current);
    if (prevCandleCountRef.current === 0 || countDiff > 10) {
      chartRef.current?.timeScale().fitContent();
    }
    prevCandleCountRef.current = candles.length;
  }, [candles]);

  // Update EMAs
  useEffect(() => {
    if (!chartRef.current) return;

    // Limpiar series previas
    emaSeriesRef.current.forEach((series) => chartRef.current?.removeSeries(series));
    emaSeriesRef.current.clear();

    for (const ema of emas) {
      const series = chartRef.current.addLineSeries({
        color: ema.color,
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: true,
        title: `EMA${ema.period}`,
      });
      series.setData(
        ema.values.map((v) => ({ time: toTime(v.time), value: v.value }))
      );
      emaSeriesRef.current.set(ema.period, series);
    }
  }, [emas]);

  // Update markers
  useEffect(() => {
    if (!candleSeriesRef.current) return;
    const mapped = markers.map((m) => ({
      time: toTime(m.time),
      position: m.position,
      color: m.color,
      shape: m.shape,
      text: m.text,
    }));
    candleSeriesRef.current.setMarkers(mapped);
  }, [markers]);

  // Update trend lines (diagonal lines connecting points)
  useEffect(() => {
    if (!chartRef.current) return;
    // Remove previous
    trendLineSeriesRef.current.forEach((s) => { try { chartRef.current?.removeSeries(s); } catch {} });
    trendLineSeriesRef.current = [];

    for (const tl of trendLines) {
      if (tl.points.length < 2) continue;
      const series = chartRef.current.addLineSeries({
        color: tl.color,
        lineWidth: (tl.lineWidth ?? 1) as 1 | 2 | 3 | 4,
        lineStyle: tl.lineStyle ?? LineStyle.Dashed,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: "", // no title on axis — too much clutter
      });
      series.setData(
        tl.points.map((p) => ({ time: toTime(p.time), value: p.value }))
      );
      trendLineSeriesRef.current.push(series);
    }
  }, [trendLines]);

  // Update horizontal lines
  useEffect(() => {
    if (!candleSeriesRef.current) return;
    priceLinesRef.current.forEach((pl) => candleSeriesRef.current?.removePriceLine(pl));
    priceLinesRef.current = [];
    for (const line of horizontalLines) {
      const pl = candleSeriesRef.current.createPriceLine({
        price: line.price,
        color: line.color,
        lineWidth: 1,
        lineStyle: line.lineStyle ?? LineStyle.Dashed,
        axisLabelVisible: line.axisLabel ?? false,
        title: line.title,
      });
      priceLinesRef.current.push(pl);
    }
  }, [horizontalLines]);

  // Pattern zone overlays: stacked labels at the top of the chart
  interface ZonePos { id: string; name: string; color: string; left: number; width: number; row: number; }
  const [zonePositions, setZonePositions] = useState<ZonePos[]>([]);
  const [hoveredZoneId, setHoveredZoneId] = useState<string | null>(null);

  useEffect(() => {
    if (!chartRef.current || patternZones.length === 0 || candles.length === 0) {
      setZonePositions([]);
      return;
    }

    const updateZones = () => {
      if (!chartRef.current) return;
      const ts = chartRef.current.timeScale();
      const raw: { id: string; name: string; color: string; left: number; right: number; width: number }[] = [];

      for (let i = 0; i < patternZones.length; i++) {
        const zone = patternZones[i];
        const fromCoord = ts.timeToCoordinate(toTime(zone.fromTime));
        const toCoord = ts.timeToCoordinate(toTime(zone.toTime));
        if (fromCoord === null || toCoord === null) continue;

        const left = Math.min(fromCoord, toCoord);
        const right = Math.max(fromCoord, toCoord);
        const width = right - left;
        if (width < 20) continue;

        raw.push({ id: zone.id ?? `z${i}`, name: zone.name, color: zone.color, left, right, width });
      }

      // Stack: assign rows to avoid overlap
      const ROW_HEIGHT = 18;
      const rows: { left: number; right: number }[][] = [];
      const positioned: ZonePos[] = [];

      for (const z of raw) {
        let assignedRow = -1;
        for (let r = 0; r < rows.length; r++) {
          const overlaps = rows[r].some((s) => !(z.right < s.left || z.left > s.right));
          if (!overlaps) { assignedRow = r; break; }
        }
        if (assignedRow === -1) {
          assignedRow = rows.length;
          rows.push([]);
        }
        rows[assignedRow].push({ left: z.left, right: z.right });
        positioned.push({ ...z, row: assignedRow });
      }

      setZonePositions(positioned);
    };

    updateZones();
    const ts = chartRef.current.timeScale();
    ts.subscribeVisibleLogicalRangeChange(updateZones);
    return () => { ts.unsubscribeVisibleLogicalRangeChange(updateZones); };
  }, [patternZones, candles]);

  // Cajas y letras: se ubican con las coordenadas del gráfico y se recalculan al mover o escalar.
  interface BoxPos { id: string; left: number; width: number; top: number; height: number; color: string; label: string; note?: string; dim?: boolean }
  interface LabelPos { id: string; left: number; top: number; text: string; color: string; center?: boolean; small?: boolean }
  const [boxPos, setBoxPos] = useState<BoxPos[]>([]);
  const [labelPos, setLabelPos] = useState<LabelPos[]>([]);
  useEffect(() => {
    const chart = chartRef.current, series = candleSeriesRef.current;
    if (!chart || !series || (boxes.length === 0 && labels.length === 0)) {
      setBoxPos([]); setLabelPos([]);
      return;
    }
    let lastKey = "";
    const update = () => {
      if (!chartRef.current || !candleSeriesRef.current) return;
      const ts = chartRef.current.timeScale();
      const plotW = ts.width();
      const paneH = Math.max(0, height - 30);
      const bp: BoxPos[] = [];
      for (const b of boxes) {
        const x0 = ts.timeToCoordinate(toTime(b.fromTime));
        const x1 = b.toTime == null ? plotW : ts.timeToCoordinate(toTime(b.toTime));
        const y0 = candleSeriesRef.current.priceToCoordinate(b.top);
        const y1 = candleSeriesRef.current.priceToCoordinate(b.bottom);
        if (x0 == null || x1 == null || y0 == null || y1 == null) continue;
        const left = Math.max(0, x0);
        const right = Math.min(plotW, x1);
        if (right - left < 12) continue;
        // Fuera del área visible de precios: no se dibuja.
        if (Math.max(y0, y1) < 0 || Math.min(y0, y1) > paneH) continue;
        bp.push({ id: b.id, left, width: right - left, top: Math.min(y0, y1), height: Math.max(3, Math.abs(y1 - y0)), color: b.color, label: b.label, note: b.note, dim: b.dim });
      }
      const lp: LabelPos[] = [];
      for (const l of labels) {
        const x = ts.timeToCoordinate(toTime(l.time));
        const y = candleSeriesRef.current.priceToCoordinate(l.price);
        if (x == null || y == null || x < 0 || x > plotW || y < 0 || y > paneH) continue;
        lp.push({ id: l.id, left: x, top: l.center ? y : l.above ? y - 20 : y + 6, text: l.text, color: l.color, center: l.center, small: l.small });
      }
      const key = JSON.stringify([bp, lp]);
      if (key === lastKey) return;
      lastKey = key;
      setBoxPos(bp); setLabelPos(lp);
    };
    update();
    const ts = chart.timeScale();
    ts.subscribeVisibleLogicalRangeChange(update);
    chart.subscribeCrosshairMove(update);
    // La escala de precios no avisa cuando cambia: se revisa cada tanto.
    const iv = setInterval(update, 400);
    return () => {
      clearInterval(iv);
      try { ts.unsubscribeVisibleLogicalRangeChange(update); chart.unsubscribeCrosshairMove(update); } catch {}
    };
  }, [boxes, labels, candles, trendLines, height]);

  const maxRow = zonePositions.length > 0 ? Math.max(...zonePositions.map((z) => z.row)) : -1;
  const zonesHeight = (maxRow + 1) * 18;

  return (
    <div style={{ position: "relative", height: `${height + zonesHeight}px`, width: "100%" }}>
      {/* Stacked zone labels */}
      {zonesHeight > 0 && (
        <div style={{ position: "relative", height: `${zonesHeight}px`, width: "100%" }}>
          {zonePositions.map((z) => {
            const isSelected = selectedZoneId === z.id;
            const isOther = selectedZoneId != null && !isSelected;
            return (
              <div key={z.id} style={{
                position: "absolute",
                top: `${z.row * 18}px`,
                left: `${z.left}px`,
                width: `${z.width}px`,
                height: "16px",
                zIndex: isSelected ? 10 : 5,
                cursor: "pointer",
                opacity: isOther ? 0.3 : 1,
                transition: "opacity 0.2s",
              }}
                onClick={() => onZoneSelect?.(isSelected ? null : z.id)}
                onMouseEnter={() => setHoveredZoneId(z.id)}
                onMouseLeave={() => setHoveredZoneId((h) => (h === z.id ? null : h))}
              >
                <div style={{
                  background: z.color,
                  height: "100%",
                  padding: "0 6px",
                  fontSize: "9px",
                  fontWeight: 600,
                  letterSpacing: "0.05em",
                  textTransform: "uppercase",
                  color: "#000",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  borderBottom: isSelected ? `2px solid ${z.color}` : "none",
                }}>
                  {z.name}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Chart */}
      <div ref={containerRef} style={{ height: `${height}px`, width: "100%" }} />

      {/* Zonas y objetivos */}
      {boxPos.map((b) => (
        <div key={`box-${b.id}`} style={{
          position: "absolute", pointerEvents: "none", zIndex: 2,
          top: `${zonesHeight + b.top}px`, left: `${b.left}px`, width: `${b.width}px`, height: `${b.height}px`,
          background: `${b.color}${b.dim ? "12" : "26"}`, border: `1px ${b.dim ? "dashed" : "solid"} ${b.color}${b.dim ? "66" : "aa"}`,
        }}>
          <div style={{
            position: "absolute", right: 4, top: "50%", transform: "translateY(-50%)", whiteSpace: "nowrap",
            fontSize: "9px", letterSpacing: "0.04em", color: b.color, opacity: b.dim ? 0.7 : 1, textShadow: "0 0 3px #09090b",
          }}>
            <span style={{ textTransform: "uppercase", fontWeight: 600 }}>{b.label}</span>
            {b.note && <span style={{ opacity: 0.75 }}> · {b.note}</span>}
          </div>
        </div>
      ))}

      {/* Letras de los giros */}
      {labelPos.map((l) => (
        <div key={`lbl-${l.id}`} style={{
          position: "absolute", pointerEvents: "none", zIndex: 2, transform: l.center ? "translate(-50%, -50%)" : "translateX(-50%)",
          top: `${zonesHeight + l.top}px`, left: `${l.left}px`, whiteSpace: "nowrap",
          fontSize: l.center ? "18px" : l.small ? "9px" : "12px", fontWeight: l.small ? 600 : 700, lineHeight: 1, color: l.color, textShadow: "0 0 4px #09090b, 0 0 2px #09090b",
        }}>{l.text}</div>
      ))}

      {/* Resaltado del patron: seleccionado (click) = fuerte, hover = vista previa suave */}
      {(selectedZoneId ?? hoveredZoneId) && zonePositions.filter((z) => z.id === (selectedZoneId ?? hoveredZoneId)).map((z) => {
        const strong = selectedZoneId === z.id;
        const dim = strong ? 0.68 : 0.35;
        const top = `${zonesHeight}px`;
        return (
          <div key={`hl-${z.id}`} style={{ pointerEvents: "none" }}>
            {/* Atenuado fuera del patron */}
            {z.left > 0 && (
              <div style={{
                position: "absolute", top, left: 0, width: `${z.left}px`, height: `${height}px`,
                background: `rgba(0,0,0,${dim})`, zIndex: 3,
              }} />
            )}
            <div style={{
              position: "absolute", top, left: `${z.left + z.width}px`, right: 0, height: `${height}px`,
              background: `rgba(0,0,0,${dim})`, zIndex: 3,
            }} />
            {/* Tinte sobre la zona del patron */}
            <div style={{
              position: "absolute", top, left: `${z.left}px`, width: `${z.width}px`, height: `${height}px`,
              background: `${z.color}${strong ? "1f" : "14"}`,
              boxShadow: strong ? `inset 0 0 0 1px ${z.color}66` : "none",
              zIndex: 3,
            }} />
            {/* Bordes verticales del patron */}
            <div style={{
              position: "absolute", top, left: `${z.left}px`, width: strong ? "2px" : "1px",
              height: `${height}px`, background: z.color, opacity: strong ? 0.9 : 0.6, zIndex: 4,
            }} />
            <div style={{
              position: "absolute", top, left: `${z.left + z.width - (strong ? 2 : 1)}px`, width: strong ? "2px" : "1px",
              height: `${height}px`, background: z.color, opacity: strong ? 0.9 : 0.6, zIndex: 4,
            }} />
          </div>
        );
      })}
    </div>
  );
});

export default CandlestickChartComponent;

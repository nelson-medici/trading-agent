"use client";
import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase";
import { AlertOctagon, AlertTriangle, X } from "lucide-react";
import { needsBinanceLink, shouldAutoResolveAlertGroup } from "@/lib/alertAutoResolve";

// Banner de ancho completo para problemas que exigen acción inmediata.
// Se muestra en todas las páginas (lo monta Shell) y pone ⚠ en el título de la pestaña.
//
// Dispara con:
//  - posiciones abiertas sin actualizar > 15 min  → los stops no se están ejecutando
//  - velas de Binance sin ingesta > 90 min          → el engine está ciego
//  - alertas de sistema critical/warning sin leer   → agrupadas por título (ej. "IP pública cambió")

const POSITIONS_STALE_MIN = 15;
const INGEST_STALE_MIN = 90;

interface Issue {
  key: string;
  level: "danger" | "warning";
  title: string;
  detail: string;
  alertTitle?: string; // si viene de alerts, permite marcarlas como resueltas
  link?: { href: string; label: string };
}

const BINANCE_API_MGMT = { href: "https://www.binance.com/en/my/settings/api-management", label: "Abrir API Management de Binance" };

function ago(min: number): string {
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  return h < 48 ? `${h} h ${min % 60} min` : `${Math.floor(h / 24)} días`;
}

export default function SystemAlertBanner() {
  const supabase = useMemo(() => createClient(), []);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [hidden, setHidden] = useState<Record<string, number>>({}); // key → hasta cuándo ocultar (ms)

  async function load() {
    const found: Issue[] = [];
    const nowMs = Date.now();
    const minutesSince = (iso: string | null | undefined) =>
      iso ? Math.floor((nowMs - new Date(iso).getTime()) / 60000) : null;

    const [posRes, hbRes, alertRes] = await Promise.all([
      supabase.from("positions").select("symbol, last_updated").order("last_updated", { ascending: true }).limit(50),
      supabase.from("heartbeats").select("metrics, reported_at").eq("service", "engine").order("reported_at", { ascending: false }).limit(1).maybeSingle(),
      supabase.from("alerts").select("title, level, message, created_at")
        .eq("category", "system").eq("acknowledged", false).in("level", ["critical", "warn"])
        .order("created_at", { ascending: false }).limit(200),
    ]);

    // 1. Posiciones congeladas
    const positions = posRes.data ?? [];
    if (positions.length > 0) {
      const oldest = minutesSince(positions[0].last_updated);
      if (oldest != null && oldest > POSITIONS_STALE_MIN) {
        const stale = positions.filter((p: any) => (minutesSince(p.last_updated) ?? 0) > POSITIONS_STALE_MIN);
        found.push({
          key: "positions-stale",
          level: "danger",
          title: `${stale.length} posición${stale.length === 1 ? "" : "es"} sin actualizar hace ${ago(oldest)}`,
          detail: `Los precios del portal están congelados y los stops no se están ejecutando (${stale.map((p: any) => p.symbol).join(", ")}).`,
        });
      }
    }

    // 2. Ingesta de Binance detenida
    // Si el engine arrancó ya ciego no hay ingest.binance: medir desde el arranque.
    const metrics = (hbRes.data?.metrics as any) ?? {};
    const binanceAt = metrics?.ingest?.binance?.at as string | undefined;
    const ingestAge = minutesSince(binanceAt ?? metrics?.started_at);
    if (ingestAge != null && ingestAge > INGEST_STALE_MIN) {
      found.push({
        key: "ingest-stale",
        level: "danger",
        link: BINANCE_API_MGMT,
        title: binanceAt ? `Sin velas de Binance hace ${ago(ingestAge)}` : `Sin velas de Binance desde el arranque (${ago(ingestAge)})`,
        detail: binanceAt ? "El engine no recibe datos de mercado desde esa hora. Revisá los logs del engine." : "El engine arrancó y todavía no logró ingerir ninguna vela. Revisá los logs del engine.",
      });
    }

    // 3. Alertas de sistema sin leer, agrupadas por título
    const groups = new Map<string, { level: string; message: string; latest: string; count: number }>();
    for (const a of alertRes.data ?? []) {
      const g = groups.get(a.title);
      if (g) g.count++;
      else groups.set(a.title, { level: a.level, message: a.message ?? "", latest: a.created_at, count: 1 });
    }
    const health = {
      heartbeatAgeMin: minutesSince((hbRes.data as any)?.reported_at),
      ingestAgeMin: binanceAt ? ingestAge : null, // sin ingesta real no hay "sano"
      ingestStaleMin: INGEST_STALE_MIN,
    };
    const autoResolved: { title: string; latest: string }[] = [];
    for (const [title, g] of groups) {
      const hbAt = (hbRes.data as any)?.reported_at;
      const quietServer = hbAt ? (new Date(hbAt).getTime() - new Date(g.latest).getTime()) / 60000 : null;
      if (shouldAutoResolveAlertGroup(title, quietServer, health)) {
        autoResolved.push({ title, latest: g.latest });
        continue;
      }
      found.push({
        key: `alert:${title}`,
        level: g.level === "critical" ? "danger" : "warning",
        title: g.count > 1 ? `${title} (×${g.count >= 200 ? "200+" : g.count})` : title,
        detail: `${g.message} · última hace ${ago(minutesSince(g.latest) ?? 0)}`,
        alertTitle: title,
        link: needsBinanceLink(title) ? BINANCE_API_MGMT : undefined,
      });
    }

    // Auto-resolver: mismo update que el botón "Resuelto"
    if (autoResolved.length > 0) {
      const results = await Promise.all(autoResolved.map((g) =>
        supabase.from("alerts")
          .update({ acknowledged: true, acknowledged_at: new Date().toISOString() })
          .eq("category", "system").eq("title", g.title).eq("acknowledged", false)
          .lte("created_at", g.latest)));
      if (results.some((r) => r.error)) console.error("auto_ack_failed", results.map((r) => r.error).filter(Boolean));
      else window.dispatchEvent(new Event("alerts-changed"));
    }

    found.sort((a, b) => (a.level === b.level ? 0 : a.level === "danger" ? -1 : 1));
    setIssues(found);
  }

  useEffect(() => {
    load();
    const iv = setInterval(() => { if (!document.hidden) load(); }, 30000);
    const onRefresh = () => load();
    window.addEventListener("alerts-changed", onRefresh);
    return () => { clearInterval(iv); window.removeEventListener("alerts-changed", onRefresh); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const visible = issues.filter((i) => !(hidden[i.key] && hidden[i.key] > Date.now()));

  // Título de la pestaña: visible aunque estés en otra pestaña
  useEffect(() => {
    const strip = (t: string) => t.replace(/^⚠ \(\d+\) /, "");
    const apply = () => {
      const base = strip(document.title);
      const want = visible.length ? `⚠ (${visible.length}) ${base}` : base;
      if (document.title !== want) document.title = want;
    };
    apply();
    const iv = setInterval(apply, 2000); // Next puede reescribir el título al navegar
    return () => { clearInterval(iv); document.title = strip(document.title); };
  }, [visible.length]);

  async function resolve(issue: Issue) {
    if (issue.alertTitle) {
      const { error } = await supabase.from("alerts")
        .update({ acknowledged: true, acknowledged_at: new Date().toISOString() })
        .eq("category", "system").eq("title", issue.alertTitle).eq("acknowledged", false);
      if (error) { console.error("ack_failed", error); return; }
      window.dispatchEvent(new Event("alerts-changed"));
      setIssues((prev) => prev.filter((i) => i.key !== issue.key));
    } else {
      // Problemas derivados del estado (no de alerts): ocultar 30 min; vuelven si persisten
      setHidden((h) => ({ ...h, [issue.key]: Date.now() + 30 * 60000 }));
    }
  }

  if (visible.length === 0) return null;

  return (
    <div className="relative z-30">
      {visible.map((i) => {
        const danger = i.level === "danger";
        const Icon = danger ? AlertOctagon : AlertTriangle;
        return (
          <div key={i.key}
            className={`flex items-start gap-3 px-4 py-2.5 border-b text-sm ${
              danger ? "bg-red-950/90 border-red-800 text-red-100" : "bg-amber-950/90 border-amber-800 text-amber-100"
            }`}>
            <Icon className={`w-5 h-5 shrink-0 mt-0.5 ${danger ? "text-red-400 animate-pulse" : "text-amber-400"}`} />
            <div className="flex-1 min-w-0">
              <div className="font-semibold">{i.title}</div>
              <div className={`text-xs ${danger ? "text-red-300/80" : "text-amber-300/80"}`}>{i.detail}</div>
              {i.link && (
                <a href={i.link.href} target="_blank" rel="noopener noreferrer"
                  className={`inline-block mt-1 text-xs font-medium underline underline-offset-2 ${
                    danger ? "text-red-200 hover:text-white" : "text-amber-200 hover:text-white"
                  }`}>
                  {i.link.label} ↗
                </a>
              )}
            </div>
            <button onClick={() => resolve(i)}
              title={i.alertTitle ? "Marcar estas alertas como resueltas" : "Ocultar 30 min (vuelve si sigue el problema)"}
              className={`shrink-0 flex items-center gap-1 px-2 py-1 text-xs border ${
                danger ? "border-red-700 hover:bg-red-900/60" : "border-amber-700 hover:bg-amber-900/60"
              }`}>
              <X className="w-3 h-3" /> {i.alertTitle ? "Resuelto" : "Ocultar 30m"}
            </button>
          </div>
        );
      })}
    </div>
  );
}

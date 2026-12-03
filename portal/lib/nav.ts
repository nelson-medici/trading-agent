/** Pestañas por sección. Una sola fuente para que todas las páginas de una sección muestren las mismas. */
export const PORTFOLIO_TABS = [
  { id: "portfolio", label: "Posiciones", href: "/portfolio" },
  { id: "history", label: "Historial", href: "/history" },
  { id: "scalper", label: "Scalper", href: "/scalper" },
];

export const MERCADO_TABS = [
  { id: "decisions", label: "Scoring", href: "/decisions" },
  { id: "triggers", label: "Triggers", href: "/triggers" },
  { id: "charts", label: "Charts", href: "/charts" },
];

export const SISTEMA_TABS = [
  { id: "config", label: "Configuración", href: "/config" },
  { id: "strategies", label: "Estrategias", href: "/strategies" },
  { id: "control", label: "Control", href: "/control" },
  { id: "alerts", label: "Alertas", href: "/alerts" },
];

/** Capital inicial por pool (USD). Baseline del proyecto; savings arranca en 0. */
export const POOL_INITIAL_USD: Record<string, number> = {
  core: 100, tactical: 100, equities: 100, scalper: 100, savings: 0,
};

export const POOL_ORDER = ["core", "tactical", "equities", "scalper"];

export const POOL_LABEL: Record<string, string> = {
  core: "Core · BTC/ETH", tactical: "Tactical · alts", equities: "Equities · acciones", scalper: "Scalper · cripto 1m/5m", savings: "Savings",
};

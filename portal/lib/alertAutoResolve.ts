// Regla determinística para auto-resolver grupos de alertas de sistema en el banner.
// Función pura (sin I/O ni Date.now implícito) para poder testearla sin runner.
//
// Reglas:
//  - Grupo de conectividad Binance/IP: se resuelve si la última alerta tiene > 15 min
//    Y el engine está sano (heartbeat < 3 min Y ingesta Binance dentro de su umbral).
//  - Cualquier otro título: se resuelve si la última alerta tiene > 24 h Y el engine está sano.
//  - Sin heartbeat o sin dato de ingesta => NO sano => no se auto-resuelve nada.

export const HEARTBEAT_FRESH_MIN = 3;
export const BINANCE_ALERT_QUIET_MIN = 15;
export const GENERIC_ALERT_QUIET_MIN = 24 * 60;

// Alertas que se resuelven actualizando la IP autorizada de la key
export const needsBinanceLink = (title: string) => /\bIP\b/.test(title) || /API key|Binance/i.test(title);

export interface EngineHealthInput {
  heartbeatAgeMin: number | null; // minutos desde heartbeats.reported_at (null = sin heartbeat)
  ingestAgeMin: number | null;    // minutos desde la última ingesta Binance (null = desconocido)
  ingestStaleMin: number;         // umbral de ingesta vieja
}

export function isEngineHealthy(h: EngineHealthInput): boolean {
  return (
    h.heartbeatAgeMin != null && h.heartbeatAgeMin < HEARTBEAT_FRESH_MIN &&
    h.ingestAgeMin != null && h.ingestAgeMin <= h.ingestStaleMin
  );
}

export function shouldAutoResolveAlertGroup(
  title: string,
  latestAlertAgeMin: number,
  health: EngineHealthInput,
): boolean {
  if (!isEngineHealthy(health)) return false;
  const quiet = needsBinanceLink(title) ? BINANCE_ALERT_QUIET_MIN : GENERIC_ALERT_QUIET_MIN;
  return latestAlertAgeMin > quiet;
}

// Regla determinística para auto-resolver grupos de alertas de sistema en el banner.
// Función pura (sin I/O ni Date.now implícito).
//
// Solo se auto-resuelven alertas de una lista explícita cuya condición deja de repetirse cuando
// desaparece la causa. Todo lo demás (kill switch, "IP pública cambió", drawdown, etc.) sigue
// requiriendo "Resuelto" manual: que el engine esté sano no prueba que esa causa se haya resuelto.
//
//  - "Binance API key rechazada": el engine la emite en cada llamada con key rechazada. Se resuelve
//    si pasaron >= 60 min entre la última alerta y el último heartbeat (ambos relojes del servidor,
//    inmune al reloj del navegador) y el engine está sano. Si vuelve a fallar, se inserta una alerta
//    nueva sin reconocer y el banner reaparece.
//  - Sin heartbeat o sin ingesta real => NO sano => no se auto-resuelve nada.

export const HEARTBEAT_FRESH_MIN = 3;
export const AUTO_RESOLVE_QUIET_MIN = 60;

// Alertas que se resuelven actualizando la IP autorizada de la key (solo para mostrar el link)
export const needsBinanceLink = (title: string) => /\bIP\b/.test(title) || /API key|Binance/i.test(title);

// Lista explícita de títulos auto-resolubles
export const isAutoResolvable = (title: string) => /Binance API key rechazada/i.test(title);

export interface EngineHealthInput {
  heartbeatAgeMin: number | null; // minutos desde heartbeats.reported_at según el navegador (null = sin heartbeat)
  ingestAgeMin: number | null;    // minutos desde la última ingesta Binance (null = desconocido)
  ingestStaleMin: number;         // umbral de ingesta vieja
}

export function isEngineHealthy(h: EngineHealthInput): boolean {
  return (
    h.heartbeatAgeMin != null && h.heartbeatAgeMin >= -5 && h.heartbeatAgeMin < HEARTBEAT_FRESH_MIN &&
    h.ingestAgeMin != null && h.ingestAgeMin <= h.ingestStaleMin
  );
}

/** quietMinServer = minutos entre la última alerta del grupo y el último heartbeat (timestamps del servidor). */
export function shouldAutoResolveAlertGroup(
  title: string,
  quietMinServer: number | null,
  health: EngineHealthInput,
): boolean {
  if (!isAutoResolvable(title)) return false;
  if (!isEngineHealthy(health)) return false;
  return quietMinServer != null && quietMinServer >= AUTO_RESOLVE_QUIET_MIN;
}

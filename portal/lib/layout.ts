/** Alto normal del gráfico de /charts. */
export const CHART_HEIGHT = 520;

/** Alto del gráfico maximizado: lo que queda de la ventana debajo de los controles, con un mínimo usable.
 * Reserva 72 px para el borde y las dos filas de etiquetas de patrones que suelen ir arriba del gráfico. */
export function maximizedChartHeight(viewportH: number, rowTop: number): number {
  return Math.max(320, Math.floor(viewportH - rowTop - 72));
}

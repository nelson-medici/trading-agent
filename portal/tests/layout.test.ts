import { describe, it, expect } from "vitest";
import { CHART_HEIGHT, maximizedChartHeight } from "../lib/layout";

describe("gráfico a pantalla completa", () => {
  it("ocupa lo que queda de la ventana debajo de los controles", () => {
    expect(maximizedChartHeight(1000, 120)).toBe(808);
    expect(maximizedChartHeight(1080.6, 100.2)).toBe(908);
  });
  it("nunca baja de un mínimo usable y en pantallas comunes es más alto que el normal", () => {
    expect(maximizedChartHeight(300, 200)).toBe(320);
    expect(maximizedChartHeight(900, 130)).toBeGreaterThan(CHART_HEIGHT);
  });
});

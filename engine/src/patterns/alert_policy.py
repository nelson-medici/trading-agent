"""
Política de avisos de patrones: solo se avisa (tabla alerts, campana del portal) un patrón cuya
ventaja después de costos esté validada. Los demás se siguen REGISTRANDO en pattern_triggers
(medición en sombra, vista v_pattern_shadow_stats), pero no generan aviso.

Por qué: E23 (engine/docs/resultados-e23-patrones-y-analizar-20261209.md) midió los patrones chartistas
y de velas sobre 2021-03..2024-06: 0 de 19 unidades le ganan a los costos. En vivo (9 días) los avisos
de auto_analyzer dejaron −1,15 % por aviso. Un aviso "[patrón] X confirmado" sugiere que hay algo
para operar cuando no lo hay; eran además la mayor parte de las ~88 mil filas de alerts.

Para habilitar un patrón: agregar (pattern_name, bias) acá, con el experimento que lo valida
(desarrollo con corrección por pruebas múltiples + holdout), por la compuerta del proyecto.
"""
from __future__ import annotations

# (pattern_name tal como se guarda en pattern_triggers, bias) -> experimento que lo valida.
EDGE_VALIDATED: dict[tuple[str, str], str] = {}


def should_alert(pattern_name: str | None, bias: str | None) -> bool:
    """True solo si el patrón tiene ventaja validada. Hoy ninguno la tiene."""
    if not pattern_name or not bias:
        return False
    return (str(pattern_name), str(bias)) in EDGE_VALIDATED

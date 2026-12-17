# E37 · auditoría prospectiva de canales de señales
Preregistro: `engine/docs/prereg-e37-auditoria-canales-20261217.md`. Corre en GitHub Actions (`.github/workflows/e37-signals.yml`),
datos append-only en la rama `e37-data` (carpeta `e37/`), reporte en `e37/report.md` de esa rama.
- `collect.py` lee t.me/s/<canal> (sin login) → messages/signals.jsonl
- `signals.py` extrae la señal · `sim.py` simula con costos · `resolve.py` resuelve + línea de base al azar · `report.py` métricas
- `ledger.py` cadena de hashes (`python -c "import ledger;print(ledger.verify('e37/messages.jsonl'))"`)
Tests: `python -m pytest research/e37/tests`.

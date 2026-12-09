"""Los .ps1 con caracteres no ASCII deben llevar BOM UTF-8: PowerShell 5.1 sin BOM los lee como ANSI (mojibake)."""
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def test_ps1_con_no_ascii_llevan_bom():
    for f in SCRIPTS.glob("*.ps1"):
        raw = f.read_bytes()
        if any(b > 127 for b in raw):
            assert raw.startswith(b"\xef\xbb\xbf"), f"{f.name} necesita BOM UTF-8"

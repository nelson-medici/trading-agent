"""
Candado de instancia única.

El 3-dic-2026 quedaron dos engines corriendo 24 minutos tras un reinicio (heartbeats dobles,
auto-tuner ejecutado dos veces en 5 s). Dos instancias pueden duplicar órdenes y ajustes.
El candado es un archivo con el PID; si existe y ese proceso sigue vivo, el nuevo engine no arranca.
"""
from __future__ import annotations

import atexit
import os
import sys
from pathlib import Path

import structlog

log = structlog.get_logger()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)  # en POSIX, señal 0 solo comprueba existencia
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire(lock_path: str | os.PathLike | None = None) -> bool:
    """True si este proceso obtuvo el candado. False si hay otro engine vivo."""
    path = Path(lock_path or Path(__file__).resolve().parents[2] / ".engine.lock")
    if path.exists():
        try:
            other = int(path.read_text().strip() or 0)
        except ValueError:
            other = 0
        if other and other != os.getpid() and _pid_alive(other):
            log.error("engine_already_running", other_pid=other, lock=str(path))
            return False
        log.warning("engine_stale_lock_removed", stale_pid=other, lock=str(path))
    path.write_text(str(os.getpid()))

    def _release() -> None:
        try:
            if path.exists() and path.read_text().strip() == str(os.getpid()):
                path.unlink()
        except OSError:
            pass

    atexit.register(_release)
    return True

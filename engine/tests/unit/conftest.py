import pytest


@pytest.fixture(autouse=True)
def _fresh_shared_config():
    """La config de la DB se comparte entre instancias de DBConfig del proceso (egress): cada test arranca sin copia."""
    from src.core.config import invalidate_shared_config
    invalidate_shared_config()
    yield
    invalidate_shared_config()

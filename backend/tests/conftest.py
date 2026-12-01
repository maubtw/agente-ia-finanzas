"""Configuración común de pruebas: base SQLite temporal y sin salir a internet."""
import os
import tempfile

# Debe ocurrir ANTES de importar app.*: la configuración se lee al importar.
_TMP = tempfile.mkdtemp(prefix="agente-pruebas-")
os.environ["DB_PATH"] = os.path.join(_TMP, "pruebas.sqlite3")
os.environ["MODELO_DIR"] = os.path.join(_TMP, "sin-modelo")
os.environ["REPORTES_DIR"] = os.path.join(_TMP, "reports")
os.environ.setdefault("TRADING_MODE", "paper")
for _v in ("MEXC_API_KEY", "MEXC_SECRET_KEY", "MEXC_API_SECRET", "EXCHANGE_API_KEY", "EXCHANGE_SECRET"):
    os.environ.pop(_v, None)

import pytest  # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"

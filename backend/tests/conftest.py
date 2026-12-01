"""Configuración común de pruebas: base SQLite temporal y sin salir a internet."""
import os
import tempfile

# Debe ocurrir ANTES de importar app.*: la configuración se lee al importar.
_TMP = tempfile.mkdtemp(prefix="agente-pruebas-")
os.environ["DB_PATH"] = os.path.join(_TMP, "pruebas.sqlite3")
os.environ["MODELO_DIR"] = os.path.join(_TMP, "sin-modelo")
os.environ["REPORTES_DIR"] = os.path.join(_TMP, "reports")
os.environ.setdefault("TRADING_MODE", "paper")
# Ninguna prueba sale a internet: hosts inexistentes por si algo escapara de los transportes simulados.
os.environ["MEXC_BASE_URL"] = "https://mexc.invalid"
os.environ["POLYMARKET_GAMMA_URL"] = "https://gamma.invalid"
os.environ["OLLAMA_URL"] = "http://127.0.0.1:9"
os.environ["CICLO_SEGUNDOS"] = "3600"
for _v in ("MEXC_API_KEY", "MEXC_SECRET_KEY", "MEXC_API_SECRET", "EXCHANGE_API_KEY", "EXCHANGE_SECRET"):
    os.environ.pop(_v, None)

import pytest  # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"

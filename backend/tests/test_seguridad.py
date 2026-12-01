"""Seguridad: lista blanca del cliente HTTP, arranque solo en Paper, rutas protegidas y grep de órdenes reales."""
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config as config_mod
from app import main
from app.config import Config, verificar_arranque
from app.data.http import crear_cliente
from app.errors import ModoNoPermitidoError, RealTradingBlockedError

RAIZ = Path(__file__).resolve().parents[2]
BACKEND = RAIZ / "backend"


def cliente_bloqueos():
    eventos, llamadas = [], []

    def handler(req):
        llamadas.append(req)
        return httpx.Response(200, json=[])

    c = crear_cliente(config_mod.config, interno=httpx.MockTransport(handler), al_bloquear=eventos.append)
    return c, eventos, llamadas


# ---- (a) el cliente HTTP rechaza POST y rutas de órdenes ------------------------------------------

@pytest.mark.anyio
@pytest.mark.parametrize("metodo, ruta", [
    ("POST", "/api/v3/order"),
    ("GET", "/api/v3/order"),
    ("DELETE", "/api/v3/order"),
    ("POST", "/api/v3/klines"),          # ruta permitida pero método prohibido
    ("GET", "/api/v3/openOrders"),
    ("GET", "/api/v3/account"),
    ("POST", "/api/v3/order/test"),
])
async def test_cliente_bloquea_ordenes_y_metodos_de_escritura(metodo, ruta):
    c, eventos, llamadas = cliente_bloqueos()
    with pytest.raises(RealTradingBlockedError) as e:
        await c.request(metodo, f"{config_mod.config.mexc_url}{ruta}")
    assert e.value.status == 403 and e.value.codigo == "OPERACION_REAL_BLOQUEADA"
    assert llamadas == []                       # nunca salió a la red
    assert eventos and eventos[0]["ruta"] == ruta and eventos[0]["metodo"] == metodo


@pytest.mark.anyio
async def test_cliente_bloquea_hosts_no_listados_y_llm_remoto():
    c, _, llamadas = cliente_bloqueos()
    for url in ("https://api.binance.com/api/v3/klines", "https://evil.example/markets",
                "https://contract.mexc.com/api/v1/private/order/submit"):
        with pytest.raises(RealTradingBlockedError):
            await c.get(url)
    remoto = Config(ollama_url="https://llm.example.com")
    c2 = crear_cliente(remoto, interno=httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(RealTradingBlockedError):
        await c2.post("https://llm.example.com/api/chat", json={})
    assert llamadas == []


@pytest.mark.anyio
async def test_cliente_permite_solo_get_de_datos_publicos():
    c, eventos, llamadas = cliente_bloqueos()
    base = config_mod.config.mexc_url
    for ruta in ("/api/v3/klines", "/api/v3/ticker/24hr", "/api/v3/exchangeInfo"):
        assert (await c.get(f"{base}{ruta}")).status_code == 200
    assert (await c.get(f"{config_mod.config.polymarket_url}/markets")).status_code == 200
    assert len(llamadas) == 4 and eventos == []


def test_api_responde_403_y_registra_en_bitacora():
    with TestClient(main.app) as c:
        r = c.post("/api/mexc/order", json={"symbol": "BTCUSDT", "side": "BUY"})
        assert r.status_code == 403
        assert r.json()["codigo"] == "OPERACION_REAL_BLOQUEADA" and r.json()["fuente"] == "seguridad"
        assert c.delete("/api/mexc/order").status_code == 403
        assert c.put("/api/polymarket/order").status_code == 403
        eventos = c.get("/api/agente/bitacora?tipo=operacion_real_bloqueada").json()["eventos"]
        assert any(e["detalle"]["ruta"] == "/api/mexc/order" for e in eventos)


# ---- (b) grep automatizado: no hay endpoints de órdenes ni claves de trading -----------------------

PATRONES_PROHIBIDOS = [
    r"/api/v3/order", r"openOrders", r"myTrades", r"/api/v3/account", r"/api/v1/private",
    r"X-MEXC-APIKEY", r"(mexc|exchange|binance)_?api_?key", r"secret_?key", r"api_?secret", r"\bhmac\b", r"signature",
    r"recvWindow", r"ccxt", r"create_order", r"place_order", r"submit_order",
]
ARCHIVOS_CODIGO = [p for d in ("backend/app", "backend/scripts", "frontend/src")
                   for p in (RAIZ / d).rglob("*") if p.suffix in {".py", ".ts", ".vue", ".js"}]


def test_grep_sin_endpoints_de_ordenes_ni_claves_de_trading():
    assert ARCHIVOS_CODIGO, "no se encontraron archivos de código para revisar"
    hallazgos = []
    for archivo in ARCHIVOS_CODIGO:
        texto = archivo.read_text(encoding="utf-8")
        if archivo.name == "config.py":
            # Única excepción: la tupla VARIABLES_PROHIBIDAS es la guardia que IMPIDE arrancar si esas
            # variables existen; se borra del texto antes de revisar para no ocultar nada más.
            texto = re.sub(r"VARIABLES_PROHIBIDAS = \([^)]*\)", "", texto)
        for patron in PATRONES_PROHIBIDOS:
            for m in re.finditer(patron, texto, re.IGNORECASE):
                linea = texto.count("\n", 0, m.start()) + 1
                hallazgos.append(f"{archivo.relative_to(RAIZ)}:{linea} → {patron}")
    assert hallazgos == [], "Código de operación real encontrado:\n" + "\n".join(hallazgos)


def test_dependencias_sin_librerias_de_exchange():
    reqs = (BACKEND / "requirements.txt").read_text().lower()
    paquete = (RAIZ / "frontend" / "package.json").read_text().lower()
    for lib in ("ccxt", "python-binance", "mexc", "pymexc"):
        assert lib not in reqs and lib not in paquete


def test_broker_solo_contiene_paper_broker():
    archivos = sorted(p.name for p in (BACKEND / "app" / "broker").glob("*.py"))
    assert set(archivos) <= {"__init__.py", "paper.py"}, archivos


def test_frontend_sin_secretos_ni_llamadas_directas():
    for archivo in (RAIZ / "frontend" / "src").rglob("*"):
        if archivo.suffix not in {".ts", ".vue"}:
            continue
        texto = archivo.read_text(encoding="utf-8")
        assert "api.mexc.com" not in texto and "gamma-api.polymarket.com" not in texto, archivo
        assert not re.search(r"VITE_\w*(KEY|SECRET|TOKEN)", texto), archivo
        assert "BACKEND_API_KEY" not in texto, archivo
    ejemplo = (RAIZ / ".env.example").read_text()
    assert not re.search(r"^VITE_\w*(KEY|SECRET|TOKEN)", ejemplo, re.MULTILINE)


# ---- (c) el arranque falla con TRADING_MODE=live -----------------------------------------------------

def test_verificar_arranque_rechaza_modos_distintos_de_paper():
    for modo in ("live", "real", "LIVE", "produccion", ""):
        cfg = Config(trading_mode=modo)
        with pytest.raises(ModoNoPermitidoError, match="EXCLUSIVAMENTE en simulación"):
            verificar_arranque(cfg, {})
    verificar_arranque(Config(trading_mode="paper"), {})


def test_verificar_arranque_rechaza_claves_de_trading_en_entorno():
    with pytest.raises(ModoNoPermitidoError, match="MEXC_SECRET_KEY"):
        verificar_arranque(Config(trading_mode="paper"), {"MEXC_SECRET_KEY": "x"})


@pytest.mark.parametrize("entorno", [{"TRADING_MODE": "live"}, {"MEXC_API_KEY": "abc"}])
def test_backend_no_arranca_en_modo_real(entorno):
    env = {**os.environ, **entorno}
    r = subprocess.run([sys.executable, "-c", "import app.main"], cwd=BACKEND, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0
    assert "ModoNoPermitidoError" in r.stderr


# ---- (d) rutas de control: 401 sin clave o con clave incorrecta --------------------------------------

RUTAS_CONTROL = [("POST", "/api/agente/iniciar"), ("POST", "/api/agente/pausar"),
                 ("POST", "/api/agente/detener"), ("PUT", "/api/agente/config"),
                 ("POST", "/api/agente/ciclo"), ("POST", "/api/agente/kill-switch/restablecer")]


@pytest.fixture
def con_clave(monkeypatch):
    monkeypatch.setattr(config_mod, "config", Config(api_key="clave-correcta-larga"))


@pytest.mark.parametrize("metodo, ruta", RUTAS_CONTROL)
@pytest.mark.parametrize("encabezados", [{}, {"X-API-Key": "incorrecta"}, {"X-API-Key": ""}])
def test_rutas_de_control_exigen_api_key(con_clave, metodo, ruta, encabezados):
    with TestClient(main.app) as c:
        r = c.request(metodo, ruta, headers=encabezados, json={})
        assert r.status_code == 401, (ruta, r.text)
        assert r.json()["codigo"] == "NO_AUTORIZADO"


def test_control_con_clave_correcta_y_transiciones(con_clave):
    h = {"X-API-Key": "clave-correcta-larga"}
    with TestClient(main.app) as c:
        c.post("/api/agente/detener", headers=h)  # deja el estado conocido
        assert c.post("/api/agente/iniciar", headers=h).json()["estado"] == "activo"
        assert c.post("/api/agente/pausar", headers=h).json()["estado"] == "pausado"
        assert c.post("/api/agente/detener", headers=h).json()["estado"] == "detenido"
        r = c.post("/api/agente/pausar", headers=h)
        assert r.status_code == 409 and r.json()["codigo"] == "AGENTE_CONFLICTO"


def test_config_no_permite_apagar_controles_ni_apalancamiento(con_clave):
    h = {"X-API-Key": "clave-correcta-larga"}
    with TestClient(main.app) as c:
        for cambio in ({"exposicion_maxima": 2.0}, {"drawdown_maximo": 0.9}, {"riesgo_por_operacion": 0.5},
                       {"max_posiciones": 3}, {"stop_loss": None}):
            r = c.put("/api/agente/config", headers=h, json=cambio)
            assert r.status_code == 422, cambio
        r = c.put("/api/agente/config", headers=h, json={"riesgo_por_operacion": 0.005})
        assert r.status_code == 200 and r.json()["limites"]["riesgo_por_operacion"] == 0.005
        c.put("/api/agente/config", headers=h, json={"riesgo_por_operacion": 0.01})


def test_sin_clave_configurada_las_rutas_de_control_quedan_cerradas(monkeypatch):
    monkeypatch.setattr(config_mod, "config", Config(api_key=""))
    with TestClient(main.app) as c:
        r = c.post("/api/agente/iniciar", headers={"X-API-Key": "x"})
        assert r.status_code == 503 and r.json()["codigo"] == "CLAVE_NO_CONFIGURADA"


def test_errores_tienen_formato_uniforme():
    with TestClient(main.app) as c:
        for r in (c.get("/api/no-existe"), c.get("/api/mexc/velas?limite=99999")):
            assert set(r.json()) == {"error", "codigo", "fuente"}, r.json()

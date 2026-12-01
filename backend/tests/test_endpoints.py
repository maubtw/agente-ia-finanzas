"""Cobertura de los endpoints públicos agregados en 1.0.0 (sin salir a internet)."""
import json

import httpx
from fastapi.testclient import TestClient

from app import config as config_mod
from app import main
from app.api.deps import cliente_http
from app.config import Config, config
from app.data.http import crear_cliente


def cliente(handler=lambda r: httpx.Response(404)):
    mock = crear_cliente(config, interno=httpx.MockTransport(handler))

    async def _dep():
        yield mock

    main.app.dependency_overrides[cliente_http] = _dep
    c = TestClient(main.app)
    c.__enter__()
    return c


def teardown_function():
    main.app.dependency_overrides.clear()


def test_reglas_del_par_desde_exchange_info():
    def h(req):
        assert req.url.path == "/api/v3/exchangeInfo" and req.method == "GET"
        return httpx.Response(200, json={"symbols": [{"symbol": "BTCUSDT", "baseSizePrecision": "0.000001",
                                                       "quotePrecision": 2, "quoteAmountPrecision": "1"}]})
    r = cliente(h).get("/api/mexc/reglas").json()
    assert r["paso_cantidad"] == 0.000001 and r["decimales_precio"] == 2 and r["nocional_minimo"] == 1.0


def test_estado_del_agente_publico_y_sin_claves():
    r = cliente().get("/api/agente/estado")
    assert r.status_code == 200
    d = r.json()
    assert d["modo"] == "paper" and d["trading_real"] is False
    assert d["portafolio"]["capital_inicial"] == 50_000.0
    assert "api_key" not in json.dumps(d).lower()


def test_listados_publicos():
    c = cliente()
    for ruta, clave in (("/api/decisiones", "decisiones"), ("/api/agente/operaciones", "operaciones"),
                        ("/api/agente/rechazos", "rechazos"), ("/api/agente/bitacora", "eventos")):
        r = c.get(ruta)
        assert r.status_code == 200 and isinstance(r.json()[clave], list), ruta


def test_ia_estado_reporta_ollama_caido():
    def h(req):
        raise httpx.ConnectError("apagado")
    r = cliente(h)
    main.app.state.gateway.cliente = crear_cliente(config, interno=httpx.MockTransport(h))
    d = r.get("/api/ia/estado").json()
    assert d["disponible"] is False and "Ollama" in d["motivo"]


def test_backtest_sin_reporte_responde_404_uniforme(monkeypatch, tmp_path):
    monkeypatch.setattr(config_mod, "config", Config(reportes_dir=tmp_path))
    r = cliente().get("/api/backtest")
    assert r.status_code == 404 and r.json()["codigo"] == "SIN_BACKTEST"


def test_backtest_devuelve_el_reporte(monkeypatch, tmp_path):
    (tmp_path / "backtest_TE.json").write_text(json.dumps({"metricas": {"rendimiento_neto": -0.0059}}))
    (tmp_path / "backtest_TE_llm.json").write_text(json.dumps({"llm": {"consultas": 26}}))
    monkeypatch.setattr(config_mod, "config", Config(reportes_dir=tmp_path))
    d = cliente().get("/api/backtest").json()
    assert d["metricas"]["rendimiento_neto"] == -0.0059 and d["comparacion_llm"]["llm"]["consultas"] == 26


def test_detener_liquida_y_ciclo_con_clave(monkeypatch):
    monkeypatch.setattr(config_mod, "config", Config(api_key="k"))
    c = cliente(lambda r: httpx.Response(503))
    main.app.state.agente.cliente = crear_cliente(config, interno=httpx.MockTransport(lambda r: httpx.Response(503)))
    h = {"X-API-Key": "k"}
    if c.get("/api/agente/estado").json()["estado"] == "detenido":
        c.post("/api/agente/iniciar", headers=h)
    r = c.post("/api/agente/detener", headers=h)
    assert r.status_code == 200 and r.json()["estado"] == "detenido" and "liquidacion" in r.json()
    r = c.post("/api/agente/ciclo", headers=h)            # MEXC simulado caído → 502 uniforme
    assert r.status_code == 502 and r.json()["codigo"] == "FUENTE_NO_DISPONIBLE"
    assert c.post("/api/agente/kill-switch/restablecer", headers=h).json() == {"kill_switch": False}

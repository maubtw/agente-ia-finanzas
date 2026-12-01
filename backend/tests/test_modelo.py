"""Pruebas del modelo versionado y de /api/pronostico. Usan un modelo sintético creado aquí y MEXC simulado."""
import json
import time

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import config as config_mod
from app import main
from app.api.deps import cliente_http, modelo_actual
from app.config import config
from app.errors import ModeloError
from app.model.registro import DIA_MS, cargar
from scripts.exportar_modelo import sintetico

N = 20


@pytest.fixture(scope="module")
def dir_modelo(tmp_path_factory):
    d = tmp_path_factory.mktemp("modelo")
    sintetico(d, n=N)
    return d


@pytest.fixture
def modelo(dir_modelo):
    return cargar(dir_modelo)


@pytest.fixture(autouse=True)
def limpiar():
    yield
    main.app.dependency_overrides.clear()


def kline(apertura_ms, close):
    return [apertura_ms, str(close), str(close), str(close), str(close), "1", apertura_ms + DIA_MS - 1, "1"]


def velas_mexc(cierres, con_abierta=True, quitar=None):
    """Velas diarias consecutivas que terminan ayer; opcionalmente agrega la de hoy (abierta)."""
    hoy = int(time.time() * 1000) // DIA_MS * DIA_MS
    n = len(cierres)
    filas = [kline(hoy - (n - i) * DIA_MS, c) for i, c in enumerate(cierres)]
    if quitar is not None:
        filas.pop(quitar)
    if con_abierta:
        filas.append(kline(hoy, 1.0))  # precio absurdo: si se usara, el pronóstico cambiaría
    return filas


def cliente(modelo, filas):
    mock = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=filas)))

    async def _http():
        yield mock

    main.app.dependency_overrides[cliente_http] = _http
    if modelo is not None:
        main.app.dependency_overrides[modelo_actual] = lambda: modelo
    c = TestClient(main.app)
    c.__enter__()
    return c


def cierres_prueba(n=N + 2):
    return list(100_000 * np.cumprod(1 + np.random.default_rng(7).normal(0, 0.02, n)))


def test_pronostico_usa_solo_velas_cerradas_y_orden_del_contrato(modelo):
    cierres = cierres_prueba()
    r = cliente(modelo, velas_mexc(cierres)).get("/api/pronostico?simbolo=btcusdt")
    assert r.status_code == 200, r.text
    d = r.json()

    ventana = np.array(cierres[-(N + 1):])
    esperado_x = (ventana[1:] / ventana[:-1] - 1)[::-1]          # r_t-0 primero
    assert np.allclose(d["entrada"]["rendimientos"], esperado_x)
    assert d["precio_cierre_t"] == pytest.approx(cierres[-1])
    assert d["rendimiento_estimado"] == pytest.approx(modelo.predecir(esperado_x))
    assert d["precio_estimado"] == pytest.approx(cierres[-1] * (1 + d["rendimiento_estimado"]))

    ayer = time.gmtime(time.time() - 86_400)
    assert d["fecha_emision"] == time.strftime("%Y-%m-%d", ayer)
    assert d["fecha_objetivo"] == time.strftime("%Y-%m-%d", time.gmtime())
    assert d["trading_real"] is False and d["modelo"]["sintetico"] is True


def test_hueco_de_calendario_no_se_rellena(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba(), quitar=10)).get("/api/pronostico")
    assert r.status_code == 422 and "Hueco de calendario" in r.json()["error"]


def test_velas_insuficientes(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba(N))).get("/api/pronostico")
    assert r.status_code == 422 and "Se necesitan 21" in r.json()["error"]


def test_simbolo_fuera_del_contrato(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba())).get("/api/pronostico?simbolo=ETHUSDT")
    assert r.status_code == 422 and "solo pronostica BTCUSDT" in r.json()["error"]


def test_sin_modelo_responde_503():
    c = cliente(None, velas_mexc(cierres_prueba()))
    main.app.state.modelo, main.app.state.modelo_error = None, "No existe contrato.json"
    r = c.get("/api/pronostico")
    assert r.status_code == 503 and "No existe contrato.json" in r.json()["error"]
    assert r.json()["codigo"] == "MODELO_NO_DISPONIBLE"
    assert c.get("/api/modelo/estado").json() == {"cargado": False, "motivo": "No existe contrato.json"}


def _copia(dir_modelo, tmp_path):
    for f in dir_modelo.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    return tmp_path


def _editar_contrato(d, cambio):
    ruta = d / "contrato.json"
    c = json.loads(ruta.read_text())
    cambio(c)
    ruta.write_text(json.dumps(c))


def test_hash_alterado_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    (d / "modelo.pkl").write_bytes((d / "modelo.pkl").read_bytes() + b"x")
    with pytest.raises(ModeloError, match="SHA-256"):
        cargar(d)


def test_version_de_sklearn_distinta_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    _editar_contrato(d, lambda c: c["versiones"].update({"scikit-learn": "0.24.2"}))
    with pytest.raises(ModeloError, match="scikit-learn 0.24.2"):
        cargar(d)


def test_orden_de_columnas_distinto_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    _editar_contrato(d, lambda c: c["columnas"].reverse())
    with pytest.raises(ModeloError, match="Orden de columnas"):
        cargar(d)


def test_caso_de_prueba_que_no_coincide_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    _editar_contrato(d, lambda c: c["caso_prueba"].update({"salida_esperada": 0.5}))
    with pytest.raises(ModeloError, match="Caso de prueba"):
        cargar(d)


def test_contrato_ausente(tmp_path):
    with pytest.raises(ModeloError, match="No existe"):
        cargar(tmp_path)


def test_verificar_solo_con_clave_del_modelo(modelo, monkeypatch):
    monkeypatch.setattr(config_mod, "config", type(config)(api_key="control", modelo_api_key="clave-modelo"))
    c = cliente(modelo, [])
    assert c.get("/api/modelo/verificar").status_code == 401
    assert c.get("/api/modelo/verificar", headers={"X-API-Key": "control"}).status_code == 401
    r = c.get("/api/modelo/verificar", headers={"X-API-Key": "clave-modelo"})
    assert r.status_code == 200 and r.json()["caso_prueba"] == "ok" and r.json()["hashes"] == "ok"
    # la clave del modelo no abre rutas de control
    assert c.post("/api/agente/iniciar", headers={"X-API-Key": "clave-modelo"}).status_code == 401


def test_verificar_sin_clave_configurada_responde_503(modelo, monkeypatch):
    monkeypatch.setattr(config_mod, "config", type(config)(modelo_api_key=""))
    r = cliente(modelo, []).get("/api/modelo/verificar", headers={"X-API-Key": "x"})
    assert r.status_code == 503 and "MODELO_API_KEY" in r.json()["error"]

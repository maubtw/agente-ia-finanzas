"""Variables sin información futura, partición temporal, model card y /api/pronostico (MEXC simulado)."""
import json
import time

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import config as config_mod
from app import main
from app.api.deps import cliente_http, modelo_actual
from app.config import config
from app.data.http import crear_cliente
from app.errors import DatosInsuficientesError, ModeloError
from app.features.indicadores import COLUMNAS, a_dataframe, calcular, fila_actual
from app.model.registro import DIA_MS, cargar
from scripts.comun import particion
from scripts.exportar_modelo import sintetico


@pytest.fixture(scope="module")
def dir_modelo(tmp_path_factory):
    d = tmp_path_factory.mktemp("modelo")
    sintetico(d)
    return d


@pytest.fixture
def modelo(dir_modelo):
    return cargar(dir_modelo)


@pytest.fixture(autouse=True)
def limpiar():
    yield
    main.app.dependency_overrides.clear()


def kline(apertura_ms, close, rango=0.01):
    return [apertura_ms, str(close), str(close * (1 + rango)), str(close * (1 - rango)), str(close), "1",
            apertura_ms + DIA_MS - 1, "1"]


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


def velas_dict(n=80, semilla=7):
    rng = np.random.default_rng(semilla)
    c = 100_000 * np.cumprod(1 + rng.normal(0, 0.02, n))
    base = 1_600_000_000_000 // DIA_MS * DIA_MS
    return [{"apertura_ms": base + i * DIA_MS, "open": c[i - 1] if i else c[0], "high": c[i] * 1.01,
             "low": c[i] * 0.99, "close": c[i], "volumen": 1.0, "cerrada": True} for i in range(n)]


def cliente(modelo, filas):
    mock = crear_cliente(config, interno=httpx.MockTransport(lambda req: httpx.Response(200, json=filas)))

    async def _http():
        yield mock

    main.app.dependency_overrides[cliente_http] = _http
    if modelo is not None:
        main.app.dependency_overrides[modelo_actual] = lambda: modelo
    c = TestClient(main.app)
    c.__enter__()
    return c


def cierres_prueba(n=40):
    return list(100_000 * np.cumprod(1 + np.random.default_rng(7).normal(0, 0.02, n)))


# ---- variables: solo información hasta t -------------------------------------------------------------

def test_variables_no_usan_informacion_futura():
    """Cambiar o quitar velas posteriores a t no altera ninguna variable de t."""
    velas = velas_dict(80)
    completo = calcular(a_dataframe(velas))
    t = 50
    truncado = calcular(a_dataframe(velas[: t + 1]))
    alterado = [dict(v) for v in velas]
    for v in alterado[t + 1:]:
        v.update(close=v["close"] * 3, high=v["high"] * 3, low=v["low"] * 0.1)
    alterado = calcular(a_dataframe(alterado))
    for col in COLUMNAS + ["sma20", "atr14"]:
        assert completo.loc[t, col] == pytest.approx(truncado.loc[t, col]), col
        assert completo.loc[t, col] == pytest.approx(alterado.loc[t, col]), col
    # el objetivo sí mira adelante (es lo único que lo hace)
    assert completo.loc[t, "y"] == pytest.approx(velas[t + 1]["close"] / velas[t]["close"] - 1)


def test_variables_coinciden_con_definicion():
    velas = velas_dict(60)
    df = calcular(a_dataframe(velas))
    c = np.array([v["close"] for v in velas])
    t = 45
    r = c[1:] / c[:-1] - 1
    assert df.loc[t, "r_t-0"] == pytest.approx(r[t - 1])
    assert df.loc[t, "r_t-19"] == pytest.approx(r[t - 20])
    assert df.loc[t, "dist_sma20"] == pytest.approx(c[t] / c[t - 19: t + 1].mean() - 1)
    assert df.loc[t, "vol20"] == pytest.approx(np.std(r[t - 20: t], ddof=1))
    assert 0 <= df.loc[t, "rsi14"] <= 100


def test_hueco_de_calendario_invalida_las_filas_afectadas():
    velas = velas_dict(80)
    del velas[40]
    df = calcular(a_dataframe(velas))
    assert not df.loc[40:59, "valida"].any()      # las 20 filas siguientes al hueco no son válidas
    assert df.loc[60:, "valida"].all()
    assert np.isnan(df.loc[39, "y"])               # el objetivo que cruza el hueco no existe


def test_particion_temporal_sin_traslape():
    df = calcular(a_dataframe(velas_dict(400)))
    p = particion(df)
    assert p["TR"]["fecha_objetivo"].max() < p["VA"]["fecha_objetivo"].min()
    assert p["VA"]["fecha_objetivo"].max() < p["TE"]["fecha_objetivo"].min()
    n = sum(len(v) for v in p.values())
    assert abs(len(p["TR"]) / n - 0.70) < 0.01 and abs(len(p["VA"]) / n - 0.15) < 0.01


def test_modelo_real_tiene_model_card_completa():
    from app.config import RAIZ
    ruta = RAIZ / "backend" / "modelos" / "btcusdt-1d-v2" / "model_card.json"
    if not ruta.is_file():
        pytest.skip("modelo real no entrenado")
    card = json.loads(ruta.read_text())
    assert card["columnas"] == COLUMNAS and card["sintetico"] is False
    for k in ("TR", "VA"):
        assert {"cero", "lineal", "ml"} <= set(card["metricas"][k])
    assert len(card["walk_forward"]) >= 5
    assert card["cortes"]["TR"]["objetivo_hasta"] < card["cortes"]["VA"]["objetivo_desde"]
    assert card["cortes"]["VA"]["objetivo_hasta"] < card["cortes"]["TE"]["objetivo_desde"]
    assert cargar(ruta.parent).autoverificar()["caso_prueba"] == "ok"


# ---- /api/pronostico -------------------------------------------------------------------------------

def test_pronostico_usa_solo_velas_cerradas_y_las_mismas_variables(modelo):
    cierres = cierres_prueba()
    filas = velas_mexc(cierres)
    r = cliente(modelo, filas).get("/api/pronostico?simbolo=btcusdt")
    assert r.status_code == 200, r.text
    d = r.json()
    cerradas = [{"apertura_ms": k[0], "open": float(k[1]), "high": float(k[2]), "low": float(k[3]),
                 "close": float(k[4]), "volumen": 1.0, "cerrada": True} for k in filas[:-1]]
    esperado = fila_actual(cerradas)
    assert d["precio_cierre_t"] == pytest.approx(cierres[-1])
    assert d["rendimiento_estimado"] == pytest.approx(modelo.predecir(esperado["x"]))
    assert d["variables"] == pytest.approx(esperado["variables"])
    ayer = time.gmtime(time.time() - 86_400)
    assert d["fecha_emision"] == time.strftime("%Y-%m-%d", ayer)
    assert d["fecha_objetivo"] == time.strftime("%Y-%m-%d", time.gmtime())
    assert d["trading_real"] is False and d["modelo"]["sintetico"] is True


def test_hueco_de_calendario_no_se_rellena(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba(), quitar=30)).get("/api/pronostico")
    assert r.status_code == 422 and "huecos de calendario" in r.json()["error"]
    assert r.json()["codigo"] == "DATOS_INSUFICIENTES"


def test_velas_insuficientes(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba(15))).get("/api/pronostico")
    assert r.status_code == 422 and "al menos 21" in r.json()["error"]


def test_fila_actual_rechaza_si_solo_hay_velas_abiertas():
    with pytest.raises(DatosInsuficientesError):
        fila_actual([{**v, "cerrada": False} for v in velas_dict(30)])


def test_simbolo_fuera_del_contrato(modelo):
    r = cliente(modelo, velas_mexc(cierres_prueba())).get("/api/pronostico?simbolo=ETHUSDT")
    assert r.status_code == 422 and "solo pronostica BTCUSDT" in r.json()["error"]


def test_sin_modelo_responde_503():
    c = cliente(None, velas_mexc(cierres_prueba()))
    main.app.state.modelo, main.app.state.modelo_error = None, "No existe model_card.json"
    r = c.get("/api/pronostico")
    assert r.status_code == 503 and "No existe model_card.json" in r.json()["error"]
    assert r.json()["codigo"] == "MODELO_NO_DISPONIBLE"
    assert c.get("/api/modelo/estado").json() == {"cargado": False, "motivo": "No existe model_card.json"}


# ---- carga segura del modelo -------------------------------------------------------------------------

def _copia(dir_modelo, tmp_path):
    for f in dir_modelo.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    return tmp_path


def _editar_card(d, cambio):
    ruta = d / "model_card.json"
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
    _editar_card(d, lambda c: c["versiones"].update({"scikit-learn": "0.24.2"}))
    with pytest.raises(ModeloError, match="scikit-learn 0.24.2"):
        cargar(d)


def test_orden_de_columnas_distinto_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    _editar_card(d, lambda c: c["columnas"].reverse())
    with pytest.raises(ModeloError, match="Orden de columnas"):
        cargar(d)


def test_caso_de_prueba_que_no_coincide_no_carga(dir_modelo, tmp_path):
    d = _copia(dir_modelo, tmp_path)
    _editar_card(d, lambda c: c["caso_prueba"].update({"salida_esperada": 0.5}))
    with pytest.raises(ModeloError, match="Caso de prueba"):
        cargar(d)


def test_card_ausente(tmp_path):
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

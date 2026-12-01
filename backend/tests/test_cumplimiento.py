"""Cumplimiento de reglas: recorre CADA operación simulada y verifica que respetó las reglas.

Se revisa (a) un backtest sintético con muchas operaciones y (b) las operaciones reales de
reports/trades_TE.csv generadas por scripts/backtest.py.
"""
import csv
import math

import numpy as np
import pandas as pd
import pytest

from app.config import RAIZ
from app.engine import backtest as bt
from app.features.indicadores import a_dataframe, calcular
from app.risk.engine import Costos, ReglasPar
from app.risk.limites import LimitesRiesgo
from app.strategy.rules import MOTIVOS_SALIDA, ParametrosEstrategia

RIESGO = LimitesRiesgo().riesgo_por_operacion
TOL = 1e-6


def datos_sinteticos(n=700, semilla=3):
    rng = np.random.default_rng(semilla)
    r = rng.normal(0.0005, 0.03, n)
    c = 30_000 * np.cumprod(1 + r)
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.004, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.015, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.015, n)))
    base = 1_600_000_000_000 // 86_400_000 * 86_400_000
    velas = [{"apertura_ms": base + i * 86_400_000, "open": o[i], "high": h[i], "low": l[i], "close": c[i],
              "volumen": 1.0, "cerrada": True} for i in range(n)]
    df = calcular(a_dataframe(velas))
    df = df[df["valida"]].reset_index(drop=True)
    pred = rng.normal(0.002, 0.004, len(df))
    return df, pred


@pytest.fixture(scope="module")
def corrida_sintetica():
    df, pred = datos_sinteticos()
    p = ParametrosEstrategia(delta=0.002, umbral_vol=0.06)
    return df, bt.ejecutar(df, pred, p, LimitesRiesgo(), Costos(), ReglasPar())


def verificar_operaciones(ops: list[dict], velas: pd.DataFrame | None = None):
    assert ops, "no hubo operaciones que verificar"
    por_fecha = velas.set_index("fecha") if velas is not None else None
    anterior_salida = None
    for o in ops:
        f = lambda k: float(o[k])  # noqa: E731 (el CSV trae texto)
        # 1) SL y TP definidos ANTES de entrar (en la decisión del día anterior a la ejecución)
        assert o["fecha_decision"] and o["fecha_decision"] < o["fecha_entrada"], o
        assert 0 < f("stop_loss") < f("take_profit"), o
        # 2) Tamaño: el riesgo planeado (con costos) no supera el 1 % del patrimonio al decidir
        assert f("riesgo_planeado") <= RIESGO * f("patrimonio_al_decidir") * (1 + TOL), o
        assert f("cantidad") > 0, o
        # 3) Solo motivos de salida definidos
        assert o["motivo_salida"] in MOTIVOS_SALIDA, o
        # 4) Sin cortos y sin solapamiento: una sola posición larga a la vez
        if anterior_salida is not None:
            assert o["fecha_entrada"] >= anterior_salida, o
        anterior_salida = o["fecha_salida"]
        assert o["fecha_salida"] >= o["fecha_entrada"]
        # 5) Las salidas por SL/TP ocurrieron de verdad en el rango de la vela
        if por_fecha is not None and o["motivo_salida"] in ("STOP_LOSS", "TAKE_PROFIT"):
            vela = por_fecha.loc[o["fecha_salida"]]
            if o["motivo_salida"] == "STOP_LOSS":
                assert float(vela["low"]) <= f("stop_loss")
            else:
                assert float(vela["high"]) >= f("take_profit") and float(vela["low"]) > f("stop_loss")
        # 6) Una salida por SL sin gap pierde como máximo el riesgo planeado (el broker reajusta la cantidad
        #    si la apertura de ejecución quedó por encima del precio de referencia)
        if o["motivo_salida"] == "STOP_LOSS" and f("precio_salida") >= f("stop_loss") * (1 - 0.0005) - 0.01:
            assert -f("pnl") <= f("riesgo_planeado") + 0.05, o


def test_cada_operacion_sintetica_cumple_las_reglas(corrida_sintetica):
    df, r = corrida_sintetica
    assert len(r["operaciones"]) >= 20
    verificar_operaciones(r["operaciones"], df)
    assert all(c["patrimonio"] > 0 for c in r["curva"])        # nunca se queda en negativo (sin apalancamiento)
    motivos = {o["motivo_salida"] for o in r["operaciones"]}
    assert {"STOP_LOSS", "SALIDA_SENAL"} <= motivos


def test_ninguna_entrada_sin_que_las_reglas_la_propusieran(corrida_sintetica):
    df, r = corrida_sintetica
    compras_decididas = {d["fecha"] for d in r["decisiones"] if d["final"] == "COMPRAR"}
    for o in r["operaciones"]:
        assert o["fecha_decision"] in compras_decididas
    for d in r["decisiones"]:
        if d["final"] == "COMPRAR":
            assert d["propuesta"] == "COMPRAR"
        assert d["final"] in ("COMPRAR", "VENDER", "MANTENER", "NO_OPERAR")


def test_kill_switch_bloquea_entradas_tras_drawdown():
    df, pred = datos_sinteticos(semilla=11)
    limites = LimitesRiesgo(drawdown_maximo=0.05, riesgo_por_operacion=0.02)
    r = bt.ejecutar(df, pred, ParametrosEstrategia(delta=0.0, umbral_vol=0.06), limites, Costos(), ReglasPar())
    eq = pd.Series([c["patrimonio"] for c in r["curva"]])
    if (eq / eq.cummax() - 1).min() <= -0.05:
        assert r["kill_switch"]
        corte = int(np.argmax((eq / eq.cummax() - 1).to_numpy() <= -0.05))
        fecha_corte = r["curva"][corte]["fecha"]
        assert all(o["fecha_decision"] <= fecha_corte for o in r["operaciones"])


def test_operaciones_reales_de_te_cumplen_las_reglas():
    ruta = RAIZ / "reports" / "trades_TE.csv"
    if not ruta.is_file():
        pytest.skip("reports/trades_TE.csv aún no existe (ejecute scripts.backtest --evaluar-te)")
    with ruta.open(encoding="utf-8") as f:
        ops = list(csv.DictReader(f))
    velas = pd.read_csv(sorted((RAIZ / "data").glob("btcusdt_1d_*.csv"))[-1])
    verificar_operaciones(ops, velas)
    for o in ops:
        assert math.isclose((float(o["take_profit"]) - float(o["stop_loss"])) > 0, True)

"""El ciclo en vivo ejecuta EXACTAMENTE lo mismo que el backtest; idempotencia y recuperación tras reinicio."""
import asyncio

import pandas as pd

from app.engine import backtest as bt
from app.engine.ciclo import AgenteVivo, cargar_reglas_par
from app.features.indicadores import COLUMNAS, a_dataframe, calcular
from app.risk.engine import Costos
from app.risk.limites import LimitesRiesgo
from app.strategy.rules import ParametrosEstrategia
from tests.util_agente import LLMQueConfirma, Mercado, ModeloFalso, crear_agente, velas_sinteticas

N, INICIO = 160, 60


def _df(klines):
    velas = [{"apertura_ms": k[0], "open": float(k[1]), "high": float(k[2]), "low": float(k[3]),
              "close": float(k[4]), "volumen": 1.0, "cerrada": True} for k in klines]
    return calcular(a_dataframe(velas))


def test_vivo_y_backtest_producen_las_mismas_operaciones(tmp_path):
    klines = velas_sinteticas(N, semilla=21, tendencia=0.001, ruido=0.025)
    mercado = Mercado(klines)
    modelo = ModeloFalso(tmp_path)
    ag, alm = crear_agente(tmp_path, mercado, modelo, LLMQueConfirma())
    acciones_vivo = {}
    for k in range(INICIO, N - 1):        # día a día, como el agente real
        mercado.hasta = k
        r = asyncio.run(ag.ejecutar_ciclo())
        for p in r["procesadas"]:
            acciones_vivo[p["fecha"]] = alm.decision(p["id"])["accion_final"]
    # Backtest con el mismo motor sobre las mismas velas
    df = _df(klines[:N - 1])
    filas = df.iloc[INICIO:N - 1]
    pred = modelo.predecir_lote(filas[COLUMNAS].to_numpy())
    params = ParametrosEstrategia(umbral_vol=0.5)
    r_bt = bt.ejecutar(filas, pred, params, LimitesRiesgo(), Costos(), cargar_reglas_par(), 50_000.0,
                       guardar_registros=True)
    acciones_bt = {d["fecha"]: d["final"] for d in r_bt["decisiones"]}
    assert acciones_vivo == acciones_bt
    ops_vivo = [(o["lado"], o["fecha"], round(o["precio"], 2), round(o["cantidad"], 6), o["motivo"])
                for o in sorted(alm.operaciones(10_000), key=lambda o: o["id"])]
    ejec_bt = [e for reg in r_bt["registros"] for e in reg["eventos"] if e["tipo"] == "ejecucion"]
    ops_bt = [(e["lado"], e["fecha"], round(e["precio"], 2), round(e["cantidad"], 6), e["motivo"]) for e in ejec_bt]
    assert len(ops_vivo) >= 6, "la prueba necesita operaciones para ser significativa"
    assert ops_vivo == ops_bt
    # Mismo patrimonio al último cierre
    sim = ag.simulador()
    assert abs(sim.broker.patrimonio(float(filas.iloc[-1]["close"])) - r_bt["registros"][-1]["patrimonio"]) < 1e-6


def test_idempotencia_y_recuperacion_tras_reinicio(tmp_path):
    klines = velas_sinteticas(120, semilla=4, tendencia=0.003, ruido=0.01)
    mercado = Mercado(klines)
    modelo = ModeloFalso(tmp_path, 0.01)
    ag, alm = crear_agente(tmp_path, mercado, modelo, LLMQueConfirma())
    for k in range(60, 80):
        mercado.hasta = k
        asyncio.run(ag.ejecutar_ciclo())
    antes = (len(alm.decisiones(1000)), len(alm.operaciones(1000)), ag.simulador().a_dict())
    # Repetir el mismo ciclo no procesa nada nuevo
    r = asyncio.run(ag.ejecutar_ciclo())
    assert r["procesadas"] == []
    assert (len(alm.decisiones(1000)), len(alm.operaciones(1000))) == antes[:2]
    # "Reinicio": un agente nuevo sobre la misma base recupera el estado exacto
    ag2 = AgenteVivo(alm, ag.control, ag.cliente, modelo, LLMQueConfirma(), reloj_ms=mercado.ahora_ms)
    assert ag2.simulador().a_dict() == antes[2]
    assert asyncio.run(ag2.ejecutar_ciclo())["procesadas"] == []
    # y continúa con la siguiente vela sin duplicar
    mercado.hasta = 80
    r = asyncio.run(ag2.ejecutar_ciclo())
    assert len(r["procesadas"]) == 1 and len(alm.decisiones(1000)) == antes[0] + 1


def test_guardar_dos_veces_la_misma_vela_no_duplica(tmp_path):
    from app.storage.db import Almacen
    alm = Almacen(tmp_path / "x.sqlite3")
    reg = {"simbolo": "BTCUSDT", "vela_ms": 1, "vela_fecha": "2025-01-01", "entradas": {}, "propuesta": {},
           "riesgo": {"verificaciones": []}, "accion_final": "NO_OPERAR",
           "operaciones": [{"lado": "COMPRA", "fecha": "2025-01-01", "precio": 1, "cantidad": 1, "comision": 0,
                            "deslizamiento": 0, "motivo": "x"}]}
    assert alm.guardar_decision(reg) is not None
    assert alm.guardar_decision(reg) is None
    assert len(alm.operaciones()) == 1


def test_rezago_de_varios_dias_se_procesa_en_orden(tmp_path):
    klines = velas_sinteticas(100, semilla=8)
    mercado = Mercado(klines)
    ag, alm = crear_agente(tmp_path, mercado, ModeloFalso(tmp_path, 0.01), LLMQueConfirma())
    mercado.hasta = 60
    asyncio.run(ag.ejecutar_ciclo())
    mercado.hasta = 65                     # el agente estuvo pausado 5 días
    r = asyncio.run(ag.ejecutar_ciclo())
    fechas = [p["fecha"] for p in r["procesadas"]]
    assert len(fechas) == 5 and fechas == sorted(fechas)
    # las velas atrasadas tienen dato viejo (> 26 h): no se permiten entradas con ellas
    for p in r["procesadas"][:-1]:
        d = alm.decision(p["id"])
        assert d["accion_final"] != "COMPRAR" or d["entradas"]["antiguedad_h"] <= 26

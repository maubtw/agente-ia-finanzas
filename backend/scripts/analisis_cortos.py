"""Análisis SOLO como evidencia: ¿qué habría pasado con la versión espejo solo-corto en VA?

Este cálculo es de investigación y vive fuera de app/: el PaperBroker no puede abrir cortos y
ninguna ruta del backend lo permite. Reglas espejo de strategy/rules.py:
    entrada corta si pronóstico < −δ y cierre < SMA20 (y volatilidad normal);
    SL = ref + k_sl·ATR, TP = ref − k_tp·ATR; salida por tiempo N; salida por señal si pronóstico > 0;
    mismos costos, deslizamiento, ejecución en la apertura de t+1 y tamaño por 1 % de riesgo.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.engine.backtest import metricas
from app.risk.engine import Costos
from app.strategy.rules import ParametrosEstrategia


def simular_cortos(filas: pd.DataFrame, pred: np.ndarray, p: ParametrosEstrategia, costos: Costos,
                   capital: float = 50_000.0, riesgo: float = 0.01) -> dict:
    s, c = costos.deslizamiento, costos.comision
    efectivo, pos, pendiente, curva, ops = capital, None, None, [], []
    pend_sl = pend_tp = 0.0
    filas = filas.reset_index(drop=True)
    for i, f in filas.iterrows():
        o, h, l, cl = float(f["open"]), float(f["high"]), float(f["low"]), float(f["close"])
        if pendiente == "ENTRAR" and pos is None and pend_sl > o > pend_tp:
            precio = o * (1 - s)                       # vender en corto más barato
            q = riesgo * efectivo / ((pend_sl * (1 + s) * (1 + c)) - precio * (1 - c))
            q = min(q, efectivo / precio)              # sin apalancamiento
            efectivo += q * precio * (1 - c)
            pos = {"q": q, "precio": precio, "sl": pend_sl, "tp": pend_tp, "dias": 0}
        elif pendiente == "SALIR" and pos is not None:
            precio = o * (1 + s)
            efectivo -= pos["q"] * precio * (1 + c)
            ops.append({"pnl": pos["q"] * (pos["precio"] - precio), "motivo_salida": "SALIDA", "dias": pos["dias"]})
            pos = None
        pendiente = None
        if pos is not None:                             # conservador: SL primero
            salida = (max(o, pos["sl"]), "STOP_LOSS") if h >= pos["sl"] else \
                     (min(o, pos["tp"]), "TAKE_PROFIT") if l <= pos["tp"] else None
            if salida:
                precio = salida[0] * (1 + s)
                efectivo -= pos["q"] * precio * (1 + c)
                ops.append({"pnl": pos["q"] * (pos["precio"] - precio), "motivo_salida": salida[1], "dias": pos["dias"]})
                pos = None
        if pos is not None:
            pos["dias"] += 1
        curva.append(efectivo - (pos["q"] * cl if pos else 0.0))
        if pos is not None:
            if pos["dias"] >= p.dias_max or pred[i] > 0:
                pendiente = "SALIR"
        elif pred[i] < -p.delta and cl < float(f["sma20"]) and float(f["vol20"]) <= p.umbral_vol:
            pendiente = "ENTRAR"
            pend_sl, pend_tp = cl + p.k_sl * float(f["atr14"]), cl - p.k_tp * float(f["atr14"])
    if pos is not None:
        precio = float(filas.iloc[-1]["close"]) * (1 + s)
        efectivo -= pos["q"] * precio * (1 + c)
        ops.append({"pnl": pos["q"] * (pos["precio"] - precio), "motivo_salida": "FIN_DEL_PERIODO", "dias": pos["dias"]})
        curva[-1] = efectivo
    eq = pd.Series(curva, index=pd.to_datetime(filas["fecha"]))
    m = metricas(eq, ops, capital)
    return {k: m[k] for k in ("rendimiento_neto", "max_drawdown", "sharpe", "operaciones", "win_rate", "profit_factor")}

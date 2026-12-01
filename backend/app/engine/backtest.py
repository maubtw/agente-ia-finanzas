"""Backtest con el MISMO Simulador que usa el ciclo en vivo, más métricas y referencias."""
from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np
import pandas as pd

from ..broker.paper import PaperBroker
from ..risk.engine import Costos, ReglasPar
from ..risk.limites import LimitesRiesgo
from ..strategy.rules import ParametrosEstrategia
from .nucleo import Decisor, Simulador, Vela

DIAS_ANIO = 365  # BTC cotiza todos los días


def ejecutar(filas: pd.DataFrame, pronosticos: Iterable[float | None], params: ParametrosEstrategia,
             limites: LimitesRiesgo, costos: Costos, par: ReglasPar, capital: float = 50_000.0,
             decisor: Decisor | None = None, guardar_registros: bool = False) -> dict[str, Any]:
    sim = Simulador(params, limites, PaperBroker(capital, costos, par))
    curva, ejecuciones, cancelaciones, registros, decisiones = [], [], [], [], []
    for (_, fila), pron in zip(filas.iterrows(), pronosticos):
        v = Vela.desde(fila)
        reg = sim.paso(v, None if pron is None else float(pron), decisor=decisor)
        for e in reg["eventos"]:
            (ejecuciones if e["tipo"] == "ejecucion" else cancelaciones).append({**e, "fecha_evento": v.fecha})
        curva.append({"fecha": v.fecha, "patrimonio": reg["patrimonio"], "close": v.close,
                      "en_posicion": sim.broker.posicion is not None})
        decisiones.append({"fecha": v.fecha, "propuesta": reg["propuesta"]["accion"],
                           "motivo": reg["propuesta"]["motivo"], "final": reg["accion_final"],
                           "motivo_final": reg["motivo_final"]})
        if guardar_registros:
            registros.append(reg)
    # Fin del periodo: se cancela la orden pendiente y se liquida al último cierre (con costos).
    ultima = filas.iloc[-1]
    sim.pendiente = None
    ej = sim.broker.liquidar(str(ultima["fecha"]), float(ultima["close"]), "FIN_DEL_PERIODO")
    if ej:
        ejecuciones.append({"tipo": "ejecucion", **ej.a_dict(), "fecha_evento": ej.fecha})
        curva[-1]["patrimonio"] = sim.broker.efectivo
    operaciones = emparejar(ejecuciones)
    eq = pd.Series([c["patrimonio"] for c in curva], index=pd.to_datetime([c["fecha"] for c in curva]))
    return {
        "metricas": metricas(eq, operaciones, capital, sim.broker),
        "curva": curva, "operaciones": operaciones, "cancelaciones": cancelaciones, "decisiones": decisiones,
        "registros": registros, "kill_switch": sim.kill_switch, "parametros": params.a_dict(),
        "limites": limites.model_dump(), "costos": {"comision": costos.comision, "deslizamiento": costos.deslizamiento},
    }


def emparejar(ejecuciones: list[dict]) -> list[dict]:
    """Convierte la secuencia COMPRA → VENTA en operaciones completas."""
    ops, abierta = [], None
    for e in ejecuciones:
        if e["lado"] == "COMPRA":
            if abierta is not None:
                raise AssertionError(f"dos compras seguidas ({abierta['fecha']} y {e['fecha']}): habría 2 posiciones")
            abierta = e
            continue
        if abierta is None:
            raise AssertionError(f"venta sin posición el {e['fecha']}: sería un corto")
        costo = abierta["cantidad"] * abierta["precio"] + abierta["comision"]
        ingreso = e["cantidad"] * e["precio"] - e["comision"]
        pnl = ingreso - costo
        ops.append({
            "fecha_decision": abierta.get("fecha_decision") or "",
            "fecha_entrada": abierta["fecha"], "precio_entrada": abierta["precio"], "cantidad": abierta["cantidad"],
            "stop_loss": abierta["stop_loss"], "take_profit": abierta["take_profit"],
            "riesgo_planeado": abierta.get("riesgo_planeado"), "patrimonio_al_decidir": abierta.get("patrimonio_al_decidir"),
            "fecha_salida": e["fecha"], "precio_salida": e["precio"], "motivo_salida": e["motivo"],
            "comisiones": abierta["comision"] + e["comision"],
            "deslizamiento": abierta["deslizamiento"] + e["deslizamiento"],
            "pnl": pnl, "rendimiento": pnl / costo,
            "dias": (pd.Timestamp(e["fecha"]) - pd.Timestamp(abierta["fecha"])).days,
        })
        abierta = None
    return ops


def _drawdown(eq: pd.Series) -> tuple[float, str | None, str | None]:
    pico = eq.cummax()
    dd = eq / pico - 1
    if dd.min() >= 0:
        return 0.0, None, None
    fondo = dd.idxmin()
    inicio = eq.loc[:fondo].idxmax()
    return float(dd.min()), str(inicio.date()), str(fondo.date())


def metricas(eq: pd.Series, ops: list[dict], capital: float, broker: PaperBroker | None = None) -> dict:
    r = eq.pct_change().dropna()
    dias = max((eq.index[-1] - eq.index[0]).days, 1)
    final = float(eq.iloc[-1])
    neto = final / capital - 1
    dd, dd_ini, dd_fin = _drawdown(pd.concat([pd.Series([capital], index=[eq.index[0] - pd.Timedelta(days=1)]), eq]))
    std = r.std(ddof=1)
    abajo = math.sqrt((np.minimum(r, 0) ** 2).mean()) if len(r) else 0.0
    ganancias = sum(o["pnl"] for o in ops if o["pnl"] > 0)
    perdidas = -sum(o["pnl"] for o in ops if o["pnl"] <= 0)
    mensual = eq.resample("ME").last()
    mensual = pd.concat([pd.Series([capital], index=[mensual.index[0] - pd.offsets.MonthEnd(1)]), mensual]).pct_change().dropna()
    motivos: dict[str, int] = {}
    for o in ops:
        motivos[o["motivo_salida"]] = motivos.get(o["motivo_salida"], 0) + 1
    return {
        "capital_inicial": capital, "patrimonio_final": final, "rendimiento_neto": neto,
        "cagr": (final / capital) ** (DIAS_ANIO / dias) - 1 if final > 0 else -1.0,
        "max_drawdown": dd, "max_drawdown_desde": dd_ini, "max_drawdown_hasta": dd_fin,
        "sharpe": float(r.mean() / std * math.sqrt(DIAS_ANIO)) if std and std > 0 else 0.0,
        "sortino": float(r.mean() / abajo * math.sqrt(DIAS_ANIO)) if abajo > 0 else 0.0,
        "profit_factor": (ganancias / perdidas) if perdidas > 0 else (math.inf if ganancias > 0 else 0.0),
        "win_rate": (sum(1 for o in ops if o["pnl"] > 0) / len(ops)) if ops else 0.0,
        "operaciones": len(ops),
        "pnl_promedio": float(np.mean([o["pnl"] for o in ops])) if ops else 0.0,
        "peor_operacion": min((o["pnl"] for o in ops), default=0.0),
        "mejor_operacion": max((o["pnl"] for o in ops), default=0.0),
        "dias_promedio": float(np.mean([o["dias"] for o in ops])) if ops else 0.0,
        "salidas_por_motivo": motivos,
        "comisiones_total": broker.comisiones_total if broker else sum(o.get("comisiones", 0.0) for o in ops),
        "deslizamiento_total": broker.deslizamiento_total if broker else sum(o.get("deslizamiento", 0.0) for o in ops),
        "dias": dias,
        "rendimiento_mensual": {str(k.date())[:7]: float(v) for k, v in mensual.items()},
        "meses_positivos": float((mensual > 0).mean()) if len(mensual) else 0.0,
    }


def comprar_y_mantener(filas: pd.DataFrame, costos: Costos, par: ReglasPar, capital: float = 50_000.0) -> dict:
    """Referencia: compra en la apertura del primer día y vende al último cierre, con los mismos costos."""
    broker = PaperBroker(capital, costos, par)
    primera, ultima = filas.iloc[0], filas.iloc[-1]
    precio = round(float(primera["open"]) * (1 + costos.deslizamiento), par.decimales_precio)
    q = par.redondear_cantidad(capital / (precio * (1 + costos.comision)))
    from ..risk.engine import Orden  # import local para evitar ciclo en tipado
    orden = Orden("COMPRA", q, float(primera["open"]), "COMPRAR_Y_MANTENER", 0.0, math.inf)
    ej_c, _ = broker.ejecutar_en_apertura(orden, str(primera["fecha"]), float(primera["open"]))
    curva = [{"fecha": str(f["fecha"]), "patrimonio": broker.patrimonio(float(f["close"]))} for _, f in filas.iterrows()]
    ej_v = broker.liquidar(str(ultima["fecha"]), float(ultima["close"]), "FIN_DEL_PERIODO")
    curva[-1]["patrimonio"] = broker.efectivo
    eq = pd.Series([c["patrimonio"] for c in curva], index=pd.to_datetime([c["fecha"] for c in curva]))
    ops = emparejar([{**ej_c.a_dict(), "tipo": "ejecucion"}, {**ej_v.a_dict(), "tipo": "ejecucion"}])
    return {"metricas": metricas(eq, ops, capital, broker), "curva": curva}


def efectivo(filas: pd.DataFrame, capital: float = 50_000.0) -> dict:
    curva = [{"fecha": str(f["fecha"]), "patrimonio": capital} for _, f in filas.iterrows()]
    eq = pd.Series([capital] * len(curva), index=pd.to_datetime([c["fecha"] for c in curva]))
    return {"metricas": metricas(eq, [], capital), "curva": curva}

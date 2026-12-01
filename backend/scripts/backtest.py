"""Backtest de la estrategia con el MISMO motor (Simulador) que usa el agente en vivo.

    cd backend && python -m scripts.backtest                 # VA: elige δ, walk-forward y análisis de cortos
    cd backend && python -m scripts.backtest --evaluar-te    # además TE, UNA sola vez, con todo congelado

Salidas en reports/: seleccion_delta_VA.json, backtest_VA.json, analisis_cortos_VA.json y, con
--evaluar-te: backtest_TE.json, trades_TE.csv, equity_TE.png. Los parámetros elegidos se guardan
en backend/modelos/<versión>/estrategia.json (los lee el agente en vivo).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.preprocessing import StandardScaler

from app.config import RAIZ, config
from app.engine import backtest as bt
from app.features.indicadores import COLUMNAS
from app.model.registro import cargar
from app.risk.engine import Costos, ReglasPar
from app.risk.limites import LimitesRiesgo
from app.strategy.rules import DELTAS_CANDIDATOS, ParametrosEstrategia
from scripts.analisis_cortos import simular_cortos
from scripts.comun import cargar_velas, particion
from scripts.entrenar_modelo import N_PLIEGUES, candidatos

CAPITAL = 50_000.0
COSTOS = Costos(comision=0.001, deslizamiento=0.0005)       # escenario principal
COSTOS_SIN_COMISION = Costos(comision=0.0, deslizamiento=0.0005)  # sensibilidad
MIN_OPERACIONES_VA = 5
CAMPOS_RESUMEN = ("rendimiento_neto", "cagr", "max_drawdown", "sharpe", "sortino", "profit_factor", "win_rate",
                  "operaciones", "comisiones_total", "deslizamiento_total", "meses_positivos")


def _limpio(x):
    """JSON no admite inf/NaN."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _limpio(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_limpio(v) for v in x]
    return x


def _guardar(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(_limpio(datos), indent=1, ensure_ascii=False, default=str), encoding="utf-8")


def resumen(m: dict) -> dict:
    return {k: m[k] for k in CAMPOS_RESUMEN}


def elegir_delta(filas, pred, base: ParametrosEstrategia, par) -> tuple[float, list[dict]]:
    """Máximo rendimiento neto en VA (costos 0.10 %) con al menos MIN_OPERACIONES_VA operaciones."""
    tabla = []
    for d in DELTAS_CANDIDATOS:
        p = ParametrosEstrategia(**{**base.a_dict(), "delta": d})
        m = bt.ejecutar(filas, pred, p, LimitesRiesgo(), COSTOS, par, CAPITAL)["metricas"]
        tabla.append({"delta": d, **resumen(m)})
    validos = [t for t in tabla if t["operaciones"] >= MIN_OPERACIONES_VA] or tabla
    mejor = max(validos, key=lambda t: (t["rendimiento_neto"], t["sharpe"]))
    return mejor["delta"], tabla


def walk_forward(dev: pd.DataFrame, plantilla, params: ParametrosEstrategia, par: ReglasPar) -> list[dict]:
    """Mismos pliegues que en entrenar_modelo.py; en cada uno el modelo se reentrena solo con el pasado."""
    n = len(dev)
    limites = np.linspace(n // 2, n, N_PLIEGUES + 1).astype(int)
    out = []
    for i in range(N_PLIEGUES):
        tr, te = dev.iloc[:limites[i]], dev.iloc[limites[i]:limites[i + 1]]
        esc = StandardScaler().fit(tr[COLUMNAS].to_numpy())
        m = clone(plantilla).fit(esc.transform(tr[COLUMNAS].to_numpy()), tr["y"].to_numpy())
        pred = m.predict(esc.transform(te[COLUMNAS].to_numpy()))
        est = bt.ejecutar(te, pred, params, LimitesRiesgo(), COSTOS, par, CAPITAL)["metricas"]
        bh = bt.comprar_y_mantener(te, COSTOS, par, CAPITAL)["metricas"]
        out.append({"pliegue": i + 1, "desde": te["fecha"].iloc[0], "hasta": te["fecha"].iloc[-1],
                    "estrategia": resumen(est), "comprar_y_mantener": resumen(bh)})
    return out


def grafica(curvas: dict[str, list[dict]], ruta: Path, titulo: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(11, 5), dpi=120)
    estilos = {"Estrategia (GBR)": ("#2f6fdf", 2.0), "Estrategia (lineal)": ("#9b59b6", 1.2),
               "Comprar y mantener": ("#e67e22", 1.6), "Efectivo": ("#7f8c8d", 1.0)}
    for nombre, curva in curvas.items():
        color, ancho = estilos.get(nombre, ("#333333", 1.0))
        ax.plot(pd.to_datetime([c["fecha"] for c in curva]), [c["patrimonio"] for c in curva], label=nombre,
                color=color, linewidth=ancho)
    ax.set_title(titulo)
    ax.set_ylabel("Patrimonio (USDT)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(ruta)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--evaluar-te", action="store_true")
    a = ap.parse_args()
    rep = config.reportes_dir
    df, info = cargar_velas()
    partes = particion(df)
    modelo = cargar(config.modelo_dir)
    par = ReglasPar.desde_dict(json.loads((RAIZ / "data" / "reglas_par_btcusdt.json").read_text()))
    base = ParametrosEstrategia(umbral_vol=float(modelo.card["umbral_vol_p95"]))
    pred = {k: {"ml": modelo.predecir_lote(v[COLUMNAS].to_numpy()),
                "lineal": modelo.predecir_lote(v[COLUMNAS].to_numpy(), "modelo_lineal")} for k, v in partes.items()}
    va = partes["VA"]

    # 1) δ elegido SOLO en VA (para el GBR y, por justicia, también para la referencia lineal)
    delta_ml, tabla_ml = elegir_delta(va, pred["VA"]["ml"], base, par)
    delta_lin, tabla_lin = elegir_delta(va, pred["VA"]["lineal"], base, par)
    params = ParametrosEstrategia(**{**base.a_dict(), "delta": delta_ml})
    params_lin = ParametrosEstrategia(**{**base.a_dict(), "delta": delta_lin})
    _guardar(rep / "seleccion_delta_VA.json", {"criterio": f"máximo rendimiento neto en VA con ≥{MIN_OPERACIONES_VA} "
                                                         f"operaciones; costos 0.10 % + 0.05 %",
                                               "ml": {"elegido": delta_ml, "tabla": tabla_ml},
                                               "lineal": {"elegido": delta_lin, "tabla": tabla_lin}})
    print(f"✔ δ elegido en VA: GBR={delta_ml}  lineal={delta_lin}")
    for t in tabla_ml:
        print(f"   δ={t['delta']:.3f}  neto={t['rendimiento_neto']:+.2%}  ops={t['operaciones']}  sharpe={t['sharpe']:.2f}")

    # 2) VA completo con los parámetros elegidos
    r_va = bt.ejecutar(va, pred["VA"]["ml"], params, LimitesRiesgo(), COSTOS, par, CAPITAL)
    bh_va = bt.comprar_y_mantener(va, COSTOS, par, CAPITAL)
    _guardar(rep / "backtest_VA.json", {"parametros": params.a_dict(), "estrategia": r_va["metricas"],
                                        "comprar_y_mantener": bh_va["metricas"]})
    print(f"  VA: estrategia {r_va['metricas']['rendimiento_neto']:+.2%} (DD {r_va['metricas']['max_drawdown']:.2%})"
          f" vs comprar y mantener {bh_va['metricas']['rendimiento_neto']:+.2%}")

    # 3) Evidencia: solo-corto empeora en VA (no existe en la app)
    cortos = simular_cortos(va, pred["VA"]["ml"], params, COSTOS)
    _guardar(rep / "analisis_cortos_VA.json", {"nota": "solo evidencia; la app no puede abrir cortos",
                                               "solo_largo": resumen(r_va["metricas"]), "solo_corto": cortos})
    print(f"  VA solo-corto (evidencia): {cortos['rendimiento_neto']:+.2%} con {cortos['operaciones']} operaciones")

    # 4) Walk-forward (TR+VA) con el mismo motor
    dev = pd.concat([partes["TR"], partes["VA"]])
    wf = walk_forward(dev, candidatos()[modelo.card["estimador"]], params, par)
    for f in wf:
        print(f"  WF{f['pliegue']} {f['desde']}…{f['hasta']}: estrategia {f['estrategia']['rendimiento_neto']:+.2%} "
              f"vs B&H {f['comprar_y_mantener']['rendimiento_neto']:+.2%}")

    estrategia = {"version_modelo": modelo.version, "parametros": params.a_dict(),
                  "costos": {"comision": COSTOS.comision, "deslizamiento": COSTOS.deslizamiento},
                  "capital_inicial": CAPITAL, "elegido_en": "VA", "creado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    (config.modelo_dir / "estrategia.json").write_text(json.dumps(estrategia, indent=2), encoding="utf-8")

    if not a.evaluar_te:
        print("TE no evaluado (use --evaluar-te una sola vez, al final).")
        return 0

    # 5) TE, una sola vez, con todo congelado
    te = partes["TE"]
    corridas = {
        "estrategia_ml": bt.ejecutar(te, pred["TE"]["ml"], params, LimitesRiesgo(), COSTOS, par, CAPITAL),
        "estrategia_ml_comision_0": bt.ejecutar(te, pred["TE"]["ml"], params, LimitesRiesgo(), COSTOS_SIN_COMISION, par, CAPITAL),
        "estrategia_lineal": bt.ejecutar(te, pred["TE"]["lineal"], params_lin, LimitesRiesgo(), COSTOS, par, CAPITAL),
        # Ablación: mismas reglas sin el modelo (pronóstico siempre positivo → solo SMA20 + stops + tiempo)
        "reglas_sin_modelo": bt.ejecutar(te, np.full(len(te), 1.0), params, LimitesRiesgo(), COSTOS, par, CAPITAL),
    }
    refs = {"comprar_y_mantener": bt.comprar_y_mantener(te, COSTOS, par, CAPITAL),
            "comprar_y_mantener_comision_0": bt.comprar_y_mantener(te, COSTOS_SIN_COMISION, par, CAPITAL),
            "efectivo": bt.efectivo(te, CAPITAL)}
    principal = corridas["estrategia_ml"]
    salida = {
        "generado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "conjunto": "TE", "periodo": {"desde": te["fecha"].iloc[0], "hasta": te["fecha"].iloc[-1], "dias": len(te)},
        "datos": info, "version_modelo": modelo.version, "parametros": params.a_dict(),
        "parametros_lineal": params_lin.a_dict(), "limites": LimitesRiesgo().model_dump(),
        "costos": {"principal": vars(COSTOS), "sensibilidad": vars(COSTOS_SIN_COMISION)}, "capital_inicial": CAPITAL,
        "resumen": {k: resumen(v["metricas"]) for k, v in {**corridas, **refs}.items()},
        "metricas": principal["metricas"],
        "comparacion": {k: v["metricas"] for k, v in {**corridas, **refs}.items()},
        "curvas": {"estrategia_ml": principal["curva"], "estrategia_lineal": corridas["estrategia_lineal"]["curva"],
                   "comprar_y_mantener": refs["comprar_y_mantener"]["curva"], "efectivo": refs["efectivo"]["curva"]},
        "operaciones": principal["operaciones"], "cancelaciones": principal["cancelaciones"],
        "kill_switch_activado": principal["kill_switch"],
        "walk_forward": wf, "seleccion_delta": {"ml": delta_ml, "lineal": delta_lin},
        "validacion_en_va": {"estrategia": resumen(r_va["metricas"]), "comprar_y_mantener": resumen(bh_va["metricas"])},
    }
    _guardar(rep / "backtest_TE.json", salida)
    with (rep / "trades_TE.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(principal["operaciones"][0].keys()) if principal["operaciones"] else ["sin_operaciones"])
        w.writeheader()
        w.writerows(principal["operaciones"])
    grafica({"Estrategia (GBR)": principal["curva"], "Estrategia (lineal)": corridas["estrategia_lineal"]["curva"],
             "Comprar y mantener": refs["comprar_y_mantener"]["curva"], "Efectivo": refs["efectivo"]["curva"]},
            rep / "equity_TE.png", f"TE {te['fecha'].iloc[0]} → {te['fecha'].iloc[-1]} · costos 0.10 % + 0.05 % · capital 50,000 USDT")
    print("✔ TE evaluado:")
    for k, v in salida["resumen"].items():
        print(f"  {k:32s} neto={v['rendimiento_neto']:+.2%}  DD={v['max_drawdown']:.2%}  sharpe={v['sharpe']:.2f}  "
              f"ops={v['operaciones']}  win={v['win_rate']:.0%}  PF={v['profit_factor']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

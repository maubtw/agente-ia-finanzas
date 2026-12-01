"""Entrena y valida el modelo de pronóstico (BTCUSDT diario) sin información futura.

    cd backend && python -m scripts.entrenar_modelo              # TR + VA + walk-forward (TE NO se toca)
    cd backend && python -m scripts.entrenar_modelo --evaluar-te # además evalúa TE UNA sola vez

Procedimiento
    1. Variables con información hasta t (features/indicadores.py); objetivo y_t = P_{t+1}/P_t − 1.
    2. Partición temporal 70/15/15 por fecha del objetivo, con asserts de no traslape.
    3. Escalador ajustado SOLO con TR.
    4. Referencias: pronóstico cero y regresión lineal. Candidatos de ML: GradientBoosting y MLP.
       La configuración se elige SOLO por RMSE en VA.
    5. Walk-forward con ventana expansiva (5 pliegues) sobre TR+VA para medir consistencia.
    6. Con --evaluar-te: métricas en TE, una sola vez, con todo lo anterior congelado.
Salida: backend/modelos/<versión>/{modelo,escalador,modelo_lineal}.pkl + model_card.json
"""
from __future__ import annotations

import argparse
import itertools
import json
import shutil
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import binomtest
from sklearn.base import clone
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

from app.features.indicadores import COLUMNAS
from app.model.registro import cargar, escribir_card
from scripts.comun import cargar_velas, cortes, particion

MODELOS = Path(__file__).resolve().parents[1] / "modelos"
VERSION = "btcusdt-1d-v2"
SEMILLA = 42
N_PLIEGUES = 5


def candidatos() -> dict[str, object]:
    c: dict[str, object] = {}
    for n, d, lr in itertools.product((100, 300), (2, 3), (0.01, 0.05)):
        c[f"GBR(n={n},prof={d},lr={lr})"] = GradientBoostingRegressor(
            n_estimators=n, max_depth=d, learning_rate=lr, subsample=0.8, random_state=SEMILLA)
    for capas, alpha in itertools.product(((16,), (32, 16)), (0.01, 1.0)):
        c[f"MLP(capas={capas},alpha={alpha})"] = MLPRegressor(
            hidden_layer_sizes=capas, alpha=alpha, max_iter=1000, learning_rate_init=1e-3,
            early_stopping=False, random_state=SEMILLA)
    return c


def metricas(y: np.ndarray, p: np.ndarray) -> dict:
    e = p - y
    out = {"n": int(len(y)), "MAE": float(np.mean(np.abs(e))), "RMSE": float(np.sqrt(np.mean(e ** 2)))}
    con_signo = p != 0
    if con_signo.any():
        aciertos = int(np.sum(np.sign(p[con_signo]) == np.sign(y[con_signo])))
        n = int(con_signo.sum())
        out["precision_direccional"] = aciertos / n
        out["p_valor_vs_50pct"] = float(binomtest(aciertos, n, 0.5, alternative="greater").pvalue)
    else:
        out["precision_direccional"] = None  # el pronóstico cero no tiene dirección
    return out


def evaluar(partes: dict, X: dict, y: dict, modelos: dict, conjuntos) -> dict:
    res = {}
    for k in conjuntos:
        res[k] = {"cero": metricas(y[k], np.zeros_like(y[k])),
                  **{nombre: metricas(y[k], m.predict(X[k])) for nombre, m in modelos.items()}}
        res[k]["siempre_sube_precision_direccional"] = float(np.mean(y[k] > 0))
    return res


def walk_forward(dev: pd.DataFrame, plantilla_ml) -> list[dict]:
    """Ventana expansiva: entrena con todo lo anterior al pliegue y evalúa en el pliegue."""
    n = len(dev)
    inicio = n // 2
    limites = np.linspace(inicio, n, N_PLIEGUES + 1).astype(int)
    pliegues = []
    for i in range(N_PLIEGUES):
        tr, te = dev.iloc[:limites[i]], dev.iloc[limites[i]:limites[i + 1]]
        esc = StandardScaler().fit(tr[COLUMNAS].to_numpy())
        Xtr, Xte = esc.transform(tr[COLUMNAS].to_numpy()), esc.transform(te[COLUMNAS].to_numpy())
        ytr, yte = tr["y"].to_numpy(), te["y"].to_numpy()
        lin = LinearRegression().fit(Xtr, ytr)
        ml = clone(plantilla_ml).fit(Xtr, ytr)
        pliegues.append({
            "pliegue": i + 1, "entrena_hasta": tr["fecha"].iloc[-1],
            "evalua_desde": te["fecha"].iloc[0], "evalua_hasta": te["fecha"].iloc[-1],
            "cero": metricas(yte, np.zeros_like(yte)), "lineal": metricas(yte, lin.predict(Xte)),
            "ml": metricas(yte, ml.predict(Xte)),
        })
    return pliegues


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", help="CSV de data/ (por defecto, el más reciente)")
    ap.add_argument("--evaluar-te", action="store_true", help="evalúa TE (hágalo UNA sola vez, al final)")
    a = ap.parse_args()

    df, info_datos = cargar_velas(a.csv)
    partes = particion(df)
    X = {k: v[COLUMNAS].to_numpy() for k, v in partes.items()}
    y = {k: v["y"].to_numpy() for k, v in partes.items()}

    escalador = StandardScaler().fit(X["TR"])          # SOLO TR
    Xs = {k: escalador.transform(v) for k, v in X.items()}

    lineal = LinearRegression().fit(Xs["TR"], y["TR"])
    seleccion = []
    ajustados = {}
    for nombre, est in candidatos().items():
        m = clone(est).fit(Xs["TR"], y["TR"])
        ajustados[nombre] = m
        p = m.predict(Xs["VA"])
        seleccion.append({"modelo": nombre, "RMSE_VA": float(np.sqrt(np.mean((p - y["VA"]) ** 2))),
                          "MAE_VA": float(np.mean(np.abs(p - y["VA"])))})
        print(f"  {nombre:38s} RMSE_VA={seleccion[-1]['RMSE_VA']:.6f}")
    seleccion.sort(key=lambda s: s["RMSE_VA"])
    elegido = seleccion[0]["modelo"]
    ml = ajustados[elegido]
    print(f"✔ Elegido en VA: {elegido}")

    conjuntos = ["TR", "VA"] + (["TE"] if a.evaluar_te else [])
    res = evaluar(partes, Xs, y, {"lineal": lineal, "ml": ml}, conjuntos)
    if not a.evaluar_te:
        res["TE"] = "no evaluado (se evalúa una sola vez con --evaluar-te)"

    dev = pd.concat([partes["TR"], partes["VA"]])
    wf = walk_forward(dev, candidatos()[elegido])

    destino = MODELOS / VERSION
    if destino.exists():
        shutil.rmtree(destino)
    destino.mkdir(parents=True)
    joblib.dump(ml, destino / "modelo.pkl")
    joblib.dump(escalador, destino / "escalador.pkl")
    joblib.dump(lineal, destino / "modelo_lineal.pkl")
    umbral_vol = float(np.quantile(partes["TR"]["vol20"], 0.95))
    escribir_card(destino, version=VERSION, simbolo="BTCUSDT", sintetico=False, estimador=elegido,
                  descripcion=f"{elegido} entrenado con TR; configuración elegida por RMSE en VA entre "
                              f"{len(seleccion)} candidatos (GradientBoosting y MLP).",
                  extra={"datos": info_datos, "cortes": cortes(partes), "metricas": res,
                         "seleccion_va": seleccion, "walk_forward": wf, "umbral_vol_p95": umbral_vol,
                         "te_evaluado": bool(a.evaluar_te), "semilla": SEMILLA})
    m = cargar(destino)  # misma validación que el backend
    print(f"✔ Modelo {m.version} guardado en {destino}")
    for k in conjuntos:
        r = res[k]
        print(f"  {k}: RMSE cero={r['cero']['RMSE']:.6f} lineal={r['lineal']['RMSE']:.6f} ml={r['ml']['RMSE']:.6f} | "
              f"DA lineal={r['lineal']['precision_direccional']:.3f} ml={r['ml']['precision_direccional']:.3f} "
              f"siempre-sube={r['siempre_sube_precision_direccional']:.3f}")
    print("  walk-forward RMSE (cero / lineal / ml):")
    for p in wf:
        print(f"    {p['pliegue']} {p['evalua_desde']}…{p['evalua_hasta']}: {p['cero']['RMSE']:.6f} / "
              f"{p['lineal']['RMSE']:.6f} / {p['ml']['RMSE']:.6f}  DA ml={p['ml']['precision_direccional']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

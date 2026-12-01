"""Exporta un modelo con su contrato a backend/modelos/<version>/.

Modelo sintético (para desarrollar sin los archivos de la práctica):
    cd backend && python -m scripts.exportar_modelo --sintetico

Modelo real de la práctica (archivos descargados de Drive: DL_Finanzas/modelos/):
    cd backend && python -m scripts.exportar_modelo \\
        --modelo ~/Descargas/regresion_lineal_avance1.pkl \\
        --escalador ~/Descargas/escalador_rezagos_avance1.pkl \\
        --config ~/Descargas/config_avance1.json \\
        --version btcusdt-1d-v1

Solo cargue .pkl propios: abrir un pickle ejecuta código.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import StandardScaler

from app.errors import ModeloError
from app.model.registro import cargar, columnas_esperadas, escribir_contrato

MODELOS = Path(__file__).resolve().parents[1] / "modelos"


def sintetico(destino: Path, n: int = 20, semilla: int = 42) -> None:
    """Regresión lineal sobre rendimientos simulados. NO representa a BTC; solo prueba la tubería."""
    rng = np.random.default_rng(semilla)
    r = rng.normal(0.0005, 0.03, 2000)
    X = np.column_stack([r[n - 1 - k: len(r) - 1 - k] for k in range(n)])  # r_t-0 … r_t-(n-1)
    y = 0.05 * X[:, 0] - 0.02 * X[:, 1] + rng.normal(0, 0.03, len(X))
    escalador = StandardScaler().fit(X)
    modelo = LinearRegression().fit(escalador.transform(X), y)
    destino.mkdir(parents=True, exist_ok=True)
    joblib.dump(modelo, destino / "modelo.pkl")
    joblib.dump(escalador, destino / "escalador.pkl")
    escribir_contrato(destino, version="sintetico-v0", simbolo="BTCUSDT", n_rezagos=n, sintetico=True,
                      descripcion="Modelo SINTÉTICO entrenado con datos simulados. Solo para probar la tubería.")


def real(destino: Path, version: str, modelo: Path, escalador: Path, config: Path, metricas: Path | None) -> None:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    n = int(cfg["n_rezagos"])
    if cfg.get("columnas_X") != columnas_esperadas(n):
        raise ModeloError(f"columnas_X de {config.name} no coincide con el orden esperado {columnas_esperadas(n)}")
    if cfg.get("intervalo") != "1d":
        raise ModeloError(f"Intervalo '{cfg.get('intervalo')}' no soportado; se espera '1d'")
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(modelo, destino / "modelo.pkl")
    shutil.copyfile(escalador, destino / "escalador.pkl")
    shutil.copyfile(config, destino / "config_practica.json")
    escribir_contrato(destino, version=version, simbolo=cfg["simbolo"], n_rezagos=n, sintetico=False,
                      descripcion="Regresión lineal de la práctica (Avance 1, capítulo 7) con 20 rezagos estandarizados.",
                      metricas_va=json.loads(metricas.read_text(encoding="utf-8")) if metricas else None,
                      extra={"practica": {k: cfg.get(k) for k in ("prop_tr", "prop_va", "semilla", "corte_va", "corte_te")}})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sintetico", action="store_true", help="genera modelos/sintetico")
    p.add_argument("--modelo", type=Path)
    p.add_argument("--escalador", type=Path)
    p.add_argument("--config", type=Path, help="config_avance1.json de la práctica")
    p.add_argument("--metricas", type=Path, help="JSON opcional con métricas de VA (MAE, RMSE, …)")
    p.add_argument("--version", default="btcusdt-1d-v1")
    a = p.parse_args()

    if a.sintetico:
        destino = MODELOS / "sintetico"
        sintetico(destino)
    else:
        if not (a.modelo and a.escalador and a.config):
            p.error("sin --sintetico se requieren --modelo, --escalador y --config")
        destino = MODELOS / a.version
        real(destino, a.version, a.modelo.expanduser(), a.escalador.expanduser(), a.config.expanduser(),
             a.metricas.expanduser() if a.metricas else None)

    try:
        m = cargar(destino)  # misma validación que hará el backend al arrancar
    except ModeloError as e:
        print(f"✘ El modelo exportado no pasa la validación: {e}", file=sys.stderr)
        return 1
    print(f"✔ Modelo {m.contrato['version']} exportado y verificado en {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

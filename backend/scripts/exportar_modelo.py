"""Genera un modelo SINTÉTICO con model card, para pruebas y desarrollo sin datos reales.

    cd backend && python -m scripts.exportar_modelo --sintetico      # → modelos/sintetico/

El modelo real se entrena con: python -m scripts.entrenar_modelo
El modelo Keras de la práctica no se incluye: sus 20 variables no coinciden con el contrato
de 24 variables de esta versión (ver docs/MODELO.md).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import StandardScaler

from app.errors import ModeloError
from app.features.indicadores import COLUMNAS
from app.model.registro import cargar, escribir_card

MODELOS = Path(__file__).resolve().parents[1] / "modelos"


def sintetico(destino: Path, semilla: int = 42) -> None:
    """Regresión lineal sobre variables simuladas. NO representa a BTC; solo prueba la tubería."""
    rng = np.random.default_rng(semilla)
    n = 2000
    X = np.column_stack([rng.normal(0, 0.03, (n, 20)), rng.normal(0, 0.05, n), np.abs(rng.normal(0.03, 0.01, n)),
                         rng.uniform(20, 80, n), np.abs(rng.normal(0.04, 0.01, n))])
    y = 0.05 * X[:, 0] - 0.02 * X[:, 1] + 0.01 * X[:, 20] + rng.normal(0, 0.03, n)
    escalador = StandardScaler().fit(X)
    modelo = LinearRegression().fit(escalador.transform(X), y)
    destino.mkdir(parents=True, exist_ok=True)
    joblib.dump(modelo, destino / "modelo.pkl")
    joblib.dump(escalador, destino / "escalador.pkl")
    joblib.dump(modelo, destino / "modelo_lineal.pkl")
    assert len(COLUMNAS) == X.shape[1]
    escribir_card(destino, version="sintetico-v0", simbolo="BTCUSDT", sintetico=True, estimador="LinearRegression",
                  descripcion="Modelo SINTÉTICO entrenado con datos simulados. Solo para probar la tubería.",
                  extra={"umbral_vol_p95": 0.05})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sintetico", action="store_true", help="genera modelos/sintetico")
    a = p.parse_args()
    if not a.sintetico:
        p.error("solo se admite --sintetico; el modelo real se entrena con scripts.entrenar_modelo")
    destino = MODELOS / "sintetico"
    sintetico(destino)
    try:
        m = cargar(destino)
    except ModeloError as e:
        print(f"✘ El modelo exportado no pasa la validación: {e}", file=sys.stderr)
        return 1
    print(f"✔ Modelo {m.version} exportado y verificado en {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

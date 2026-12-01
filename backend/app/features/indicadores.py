"""Variables del modelo calculadas SOLO con información disponible al cierre de t.

Se usan las mismas funciones en el entrenamiento, el backtest y el ciclo en vivo, de modo que
una vela produce exactamente las mismas variables en los tres lugares.

Variables (24):
    r_t-0 … r_t-19   rendimientos simples rezagados, r_t = C_t / C_{t-1} − 1
    dist_sma20       C_t / SMA20_t − 1
    vol20            desviación estándar de r en los últimos 20 días
    rsi14            RSI de 14 días con medias simples (Cutler): ventana finita, sin dependencia
                     de toda la historia, para que vivo y backtest coincidan exactamente
    atr14_pct        ATR14_t / C_t, con ATR = media simple de 14 rangos verdaderos

Objetivo: y_t = C_{t+1} / C_t − 1 (lo único que mira hacia adelante; nunca entra como variable).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..errors import DatosInsuficientesError

DIA_MS = 86_400_000
N_REZAGOS = 20
COLUMNAS = [f"r_t-{k}" for k in range(N_REZAGOS)] + ["dist_sma20", "vol20", "rsi14", "atr14_pct"]
# Velas consecutivas necesarias para que todas las variables de t existan (r_t-19 usa C_{t-20}).
VENTANA_MINIMA = N_REZAGOS + 1


def a_dataframe(velas: list[dict]) -> pd.DataFrame:
    """Lista de velas normalizadas (data/mexc.py) → DataFrame ordenado. Excluye velas abiertas."""
    cerradas = [v for v in velas if v.get("cerrada", True)]
    if not cerradas:
        raise DatosInsuficientesError("No hay velas cerradas")
    df = pd.DataFrame(cerradas)[["apertura_ms", "open", "high", "low", "close", "volumen"]]
    df = df.drop_duplicates("apertura_ms").sort_values("apertura_ms").reset_index(drop=True)
    df["fecha"] = pd.to_datetime(df["apertura_ms"], unit="ms", utc=True).dt.strftime("%Y-%m-%d")
    return df


def calcular(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega variables, indicadores absolutos (sma20, atr14) y el objetivo y.

    Todas las ventanas son hacia atrás (rolling), salvo `y` que usa shift(-1).
    Una fila es válida solo si sus 21 velas previas son días consecutivos (no se rellenan huecos).
    """
    out = df.copy()
    c, h, l = out["close"], out["high"], out["low"]
    r = c / c.shift(1) - 1
    for k in range(N_REZAGOS):
        out[f"r_t-{k}"] = r.shift(k)
    out["sma20"] = c.rolling(20).mean()
    out["dist_sma20"] = c / out["sma20"] - 1
    out["vol20"] = r.rolling(20).std(ddof=1)
    delta = c.diff()
    ganancia = delta.clip(lower=0).rolling(14).mean()
    perdida = (-delta.clip(upper=0)).rolling(14).mean()
    rs = ganancia / perdida.replace(0, np.nan)
    out["rsi14"] = np.where(perdida == 0, 100.0, 100 - 100 / (1 + rs))
    out.loc[perdida.isna(), "rsi14"] = np.nan
    rango_verdadero = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    rango_verdadero[c.shift(1).isna()] = np.nan
    out["atr14"] = rango_verdadero.rolling(14).mean()
    out["atr14_pct"] = out["atr14"] / c
    # Consecutividad: las últimas VENTANA_MINIMA aperturas deben estar separadas exactamente un día.
    paso_ok = (out["apertura_ms"].diff() == DIA_MS).astype(float)
    out["consecutiva"] = paso_ok.rolling(VENTANA_MINIMA - 1).sum() == VENTANA_MINIMA - 1
    out["valida"] = out["consecutiva"] & out[COLUMNAS].notna().all(axis=1) & np.isfinite(out[COLUMNAS]).all(axis=1)
    # Objetivo (mira hacia adelante): solo si la vela siguiente es el día siguiente.
    siguiente_ok = out["apertura_ms"].shift(-1) - out["apertura_ms"] == DIA_MS
    out["y"] = np.where(siguiente_ok, c.shift(-1) / c - 1, np.nan)
    out["fecha_objetivo"] = out["fecha"].shift(-1)
    return out


def fila_actual(velas: list[dict]) -> dict:
    """Variables de la ÚLTIMA vela cerrada (uso en vivo). Lanza error si no es válida."""
    df = calcular(a_dataframe(velas))
    if len(df) < VENTANA_MINIMA:
        raise DatosInsuficientesError(f"Se necesitan al menos {VENTANA_MINIMA} velas diarias cerradas y hay {len(df)}")
    u = df.iloc[-1]
    if not bool(u["valida"]):
        raise DatosInsuficientesError(
            f"Las variables de {u['fecha']} no son válidas: hay huecos de calendario en las últimas "
            f"{VENTANA_MINIMA} velas o datos no finitos; no se rellenan y el pronóstico no se emite")
    return {
        "fecha": u["fecha"], "apertura_ms": int(u["apertura_ms"]),
        "open": float(u["open"]), "high": float(u["high"]), "low": float(u["low"]), "close": float(u["close"]),
        "sma20": float(u["sma20"]), "atr14": float(u["atr14"]),
        "x": np.array([float(u[col]) for col in COLUMNAS]),
        "variables": {col: float(u[col]) for col in COLUMNAS},
    }

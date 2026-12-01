"""Utilidades compartidas por entrenamiento y backtest: carga del CSV versionado y partición temporal."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from app.config import RAIZ
from app.features.indicadores import a_dataframe, calcular

DATOS = RAIZ / "data"
PROPORCIONES = (0.70, 0.15, 0.15)


def ruta_csv(ruta: str | Path | None = None) -> Path:
    if ruta:
        return Path(ruta)
    candidatos = sorted(DATOS.glob("btcusdt_1d_*.csv"))
    if not candidatos:
        raise FileNotFoundError("No hay CSV en data/. Ejecute: python -m scripts.descargar_datos")
    return candidatos[-1]


def cargar_velas(ruta: str | Path | None = None) -> tuple[pd.DataFrame, dict]:
    """Devuelve (DataFrame con variables y objetivo, metadatos del CSV)."""
    p = ruta_csv(ruta)
    crudo = pd.read_csv(p)
    velas = crudo.assign(cerrada=True).to_dict("records")
    meta_ruta = p.with_suffix(".meta.json")
    meta = json.loads(meta_ruta.read_text(encoding="utf-8")) if meta_ruta.is_file() else {}
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    if meta.get("sha256") and meta["sha256"] != sha:
        raise ValueError(f"El SHA-256 de {p.name} no coincide con su .meta.json: el CSV cambió")
    return calcular(a_dataframe(velas)), {"archivo": p.name, "sha256": sha, "periodo": meta.get("periodo")}


def particion(df: pd.DataFrame, proporciones=PROPORCIONES) -> dict[str, pd.DataFrame]:
    """Partición temporal 70/15/15 por FECHA DEL OBJETIVO, sin traslape (con asserts)."""
    datos = df[df["valida"] & df["y"].notna()].sort_values("fecha_objetivo").reset_index(drop=True)
    n = len(datos)
    i_tr, i_va = int(n * proporciones[0]), int(n * (proporciones[0] + proporciones[1]))
    partes = {"TR": datos.iloc[:i_tr], "VA": datos.iloc[i_tr:i_va], "TE": datos.iloc[i_va:]}
    tr, va, te = partes["TR"], partes["VA"], partes["TE"]
    # Sin traslape: todo objetivo de TR es anterior a todo objetivo de VA, y VA anterior a TE.
    assert tr["fecha_objetivo"].max() < va["fecha_objetivo"].min(), "traslape TR/VA en fecha objetivo"
    assert va["fecha_objetivo"].max() < te["fecha_objetivo"].min(), "traslape VA/TE en fecha objetivo"
    # El objetivo de la última fila de TR (cierre de t+1) es, a lo sumo, la fecha de la primera fila de VA.
    assert tr["fecha_objetivo"].max() <= va["fecha"].min(), "un objetivo de TR cae dentro de VA"
    assert va["fecha_objetivo"].max() <= te["fecha"].min(), "un objetivo de VA cae dentro de TE"
    assert set(tr["fecha"]).isdisjoint(va["fecha"]) and set(va["fecha"]).isdisjoint(te["fecha"])
    return partes


def cortes(partes: dict[str, pd.DataFrame]) -> dict:
    return {k: {"filas": len(v), "desde": v["fecha"].iloc[0], "hasta": v["fecha"].iloc[-1],
                "objetivo_desde": v["fecha_objetivo"].iloc[0], "objetivo_hasta": v["fecha_objetivo"].iloc[-1]}
            for k, v in partes.items()}

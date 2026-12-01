"""Descarga velas diarias CERRADAS de BTCUSDT en MEXC (paginadas) y las versiona en data/.

    cd backend && python -m scripts.descargar_datos            # crea data/btcusdt_1d_<fecha>.csv + .meta.json

Usa el mismo cliente HTTP con lista blanca que el backend (solo GET de datos públicos).
Auditoría: orden, duplicados, faltantes (días sin vela) y vela abierta excluida.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

from app.config import RAIZ, config
from app.data import mexc
from app.data.http import crear_cliente

DATOS = RAIZ / "data"
DIA_MS = 86_400_000
INICIO_MS = 1506787200000  # 2017-10-01, primera vela de BTCUSDT en MEXC (firstOpenTime de exchangeInfo)


def auditar(velas: list[dict]) -> tuple[list[dict], dict]:
    aperturas = [v["apertura_ms"] for v in velas]
    abiertas = [v for v in velas if not v["cerrada"]]
    cerradas = [v for v in velas if v["cerrada"]]
    duplicadas = len(aperturas) - len(set(aperturas))
    ordenadas = all(a < b for a, b in zip(aperturas, aperturas[1:]))
    faltantes = []
    for a, b in zip(cerradas, cerradas[1:]):
        hueco = (b["apertura_ms"] - a["apertura_ms"]) // DIA_MS - 1
        if hueco > 0:
            faltantes.append({"despues_de": _f(a["apertura_ms"]), "antes_de": _f(b["apertura_ms"]), "dias": int(hueco)})
    invalidas = [_f(v["apertura_ms"]) for v in cerradas
                 if not (v["low"] <= min(v["open"], v["close"]) <= max(v["open"], v["close"]) <= v["high"] and v["low"] > 0)]
    reporte = {
        "velas_recibidas": len(velas), "velas_cerradas": len(cerradas),
        "velas_abiertas_excluidas": [_f(v["apertura_ms"]) for v in abiertas],
        "duplicadas": duplicadas, "ordenadas": ordenadas,
        "dias_faltantes": sum(x["dias"] for x in faltantes), "huecos": faltantes,
        "velas_ohlc_inconsistentes": invalidas,
    }
    return cerradas, reporte


def _f(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).date().isoformat()


async def descargar(simbolo: str) -> tuple[list[dict], dict]:
    async with crear_cliente(config) as cliente:
        hasta = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
        velas = await mexc.velas_historicas(cliente, simbolo, INICIO_MS, hasta)
        reglas = await mexc.reglas_par(cliente, simbolo)
    return velas, reglas


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--simbolo", default="BTCUSDT")
    a = p.parse_args()
    velas, reglas = asyncio.run(descargar(a.simbolo))
    cerradas, auditoria = auditar(velas)
    if len(cerradas) < 1500:
        print(f"✘ Solo hay {len(cerradas)} velas cerradas; se requieren al menos 1,500", file=sys.stderr)
        return 1
    if auditoria["duplicadas"] or not auditoria["ordenadas"]:
        print(f"✘ Auditoría falló: {auditoria}", file=sys.stderr)
        return 1
    hoy = dt.date.today().isoformat()
    nombre = f"{a.simbolo.lower()}_1d_{hoy}"
    DATOS.mkdir(exist_ok=True)
    df = pd.DataFrame(cerradas)[["apertura_ms", "open", "high", "low", "close", "volumen", "cierre_ms"]]
    df.insert(0, "fecha", df["apertura_ms"].map(_f))
    ruta = DATOS / f"{nombre}.csv"
    df.to_csv(ruta, index=False)
    meta = {
        "archivo": ruta.name, "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(),
        "fuente": "MEXC Spot API v3 GET /api/v3/klines (pública), interval=1d, paginada con startTime/endTime",
        "simbolo": a.simbolo, "intervalo": "1d", "zona_horaria": "UTC (apertura de la vela)",
        "descargado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "periodo": {"desde": df["fecha"].iloc[0], "hasta": df["fecha"].iloc[-1]},
        "filas": len(df), "auditoria": auditoria, "reglas_par": reglas,
    }
    (DATOS / f"{nombre}.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    (DATOS / "reglas_par_btcusdt.json").write_text(json.dumps(reglas, indent=2), encoding="utf-8")
    print(f"✔ {len(df)} velas cerradas {meta['periodo']} → {ruta}")
    print(f"  auditoría: duplicadas={auditoria['duplicadas']} ordenadas={auditoria['ordenadas']} "
          f"faltantes={auditoria['dias_faltantes']} abiertas_excluidas={auditoria['velas_abiertas_excluidas']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Datos públicos de MEXC Spot (solo GET; sin claves ni rutas de órdenes)."""
from __future__ import annotations

import time

import httpx

from ..config import config
from ..errors import EntradaInvalidaError, ProveedorError
from .http import get_json

FUENTE = "MEXC"
INTERVALOS = {"1d", "4h", "60m"}
DIA_MS = 86_400_000
PAGINA = 500  # MEXC devuelve como máximo 500 velas por consulta con startTime/endTime


def validar_simbolo(simbolo: str) -> str:
    s = simbolo.upper()
    if s not in config.simbolos_permitidos:
        raise EntradaInvalidaError(
            f"Símbolo '{simbolo}' no permitido. Permitidos: {', '.join(config.simbolos_permitidos)}", FUENTE)
    return s


def _normalizar(crudo: list, ahora_ms: int) -> list[dict]:
    filas = []
    for k in crudo:
        try:
            filas.append({
                "apertura_ms": int(k[0]),
                "open": float(k[1]), "high": float(k[2]), "low": float(k[3]), "close": float(k[4]),
                "volumen": float(k[5]),
                "cierre_ms": int(k[6]),
                "cerrada": int(k[6]) < ahora_ms,  # una vela abierta no es definitiva
            })
        except (IndexError, TypeError, ValueError) as e:
            raise ProveedorError(f"vela con formato inesperado ({e}): {str(k)[:80]}", FUENTE) from e
    filas.sort(key=lambda f: f["apertura_ms"])
    return filas


async def ticker_24h(cliente: httpx.AsyncClient, simbolo: str) -> dict:
    s = validar_simbolo(simbolo)
    d = await get_json(cliente, FUENTE, f"{config.mexc_url}/api/v3/ticker/24hr", {"symbol": s})
    try:
        ultimo, apertura = float(d["lastPrice"]), float(d.get("openPrice") or 0)
        return {
            "simbolo": s,
            "ultimo": ultimo,
            # Se calcula con apertura y último precio para no depender de la escala de priceChangePercent.
            "cambio_pct": (ultimo / apertura - 1) * 100 if apertura else None,
            "maximo": float(d["highPrice"]),
            "minimo": float(d["lowPrice"]),
            "volumen": float(d["volume"]),
            "fuente": FUENTE,
        }
    except (KeyError, TypeError, ValueError) as e:
        raise ProveedorError(f"ticker con formato inesperado (falta o es inválido {e})", FUENTE) from e


async def velas(cliente: httpx.AsyncClient, simbolo: str, intervalo: str = "1d", limite: int = 30) -> dict:
    s = validar_simbolo(simbolo)
    if intervalo not in INTERVALOS:
        raise EntradaInvalidaError(f"Intervalo '{intervalo}' no permitido. Use: {', '.join(sorted(INTERVALOS))}",
                                   FUENTE)
    limite = max(1, min(limite, PAGINA))
    crudo = await get_json(cliente, FUENTE, f"{config.mexc_url}/api/v3/klines",
                           {"symbol": s, "interval": intervalo, "limit": limite})
    if not isinstance(crudo, list):
        raise ProveedorError("klines no devolvió una lista", FUENTE)
    return {"simbolo": s, "intervalo": intervalo, "velas": _normalizar(crudo, int(time.time() * 1000)),
            "fuente": FUENTE}


async def velas_historicas(cliente: httpx.AsyncClient, simbolo: str, desde_ms: int, hasta_ms: int) -> list[dict]:
    """Velas diarias paginadas con startTime/endTime (500 por página). Devuelve TODAS, marcadas cerrada/abierta."""
    s = validar_simbolo(simbolo)
    ahora = int(time.time() * 1000)
    todas: dict[int, dict] = {}
    inicio = desde_ms
    while inicio <= hasta_ms:
        fin = min(inicio + PAGINA * DIA_MS - 1, hasta_ms)
        crudo = await get_json(cliente, FUENTE, f"{config.mexc_url}/api/v3/klines",
                               {"symbol": s, "interval": "1d", "startTime": inicio, "endTime": fin, "limit": PAGINA})
        for v in _normalizar(crudo if isinstance(crudo, list) else [], ahora):
            todas[v["apertura_ms"]] = v
        inicio = fin + 1
    return [todas[k] for k in sorted(todas)]


async def reglas_par(cliente: httpx.AsyncClient, simbolo: str) -> dict:
    """Tamaño mínimo y precisión del par desde exchangeInfo (para que el PaperBroker los respete)."""
    s = validar_simbolo(simbolo)
    d = await get_json(cliente, FUENTE, f"{config.mexc_url}/api/v3/exchangeInfo", {"symbol": s})
    try:
        info = next(x for x in d["symbols"] if x["symbol"] == s)
        paso = float(info["baseSizePrecision"])
        return {
            "simbolo": s,
            "paso_cantidad": paso,                       # p. ej. 0.000001 BTC
            "cantidad_minima": paso,
            "decimales_precio": int(info["quotePrecision"]),
            "nocional_minimo": float(info.get("quoteAmountPrecision") or 1),  # USDT mínimos por orden
            "fuente": FUENTE,
        }
    except (KeyError, StopIteration, TypeError, ValueError) as e:
        raise ProveedorError(f"exchangeInfo sin datos válidos para {s} ({e})", FUENTE) from e

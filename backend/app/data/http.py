"""Único cliente HTTP saliente del backend, con lista blanca.

Toda solicitud pasa por `TransporteListaBlanca` ANTES de salir a la red. Solo se permite:

    MEXC (datos públicos)       GET  /api/v3/klines, /api/v3/ticker/24hr, /api/v3/exchangeInfo
    Polymarket Gamma            GET  /markets
    Ollama local (loopback)     POST /api/chat · GET /api/tags, /api/version   (solo 127.0.0.1/localhost)

Cualquier otro host, método o ruta (por ejemplo POST, DELETE o una ruta de órdenes del exchange)
lanza RealTradingBlockedError, se registra en la bitácora y la API responde 403. Como la
verificación vive en el transporte, ni siquiera un `cliente.post(...)` escrito por error puede
saltársela.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from ..errors import ProveedorError, RealTradingBlockedError

log = logging.getLogger("agente.http")

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class Regla:
    host: str
    metodo: str
    rutas: frozenset[str]
    fuente: str


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def reglas_desde_config(cfg) -> list[Regla]:
    reglas = [
        Regla(_host(cfg.mexc_url), "GET",
              frozenset({"/api/v3/klines", "/api/v3/ticker/24hr", "/api/v3/exchangeInfo"}), "MEXC"),
        Regla(_host(cfg.polymarket_url), "GET", frozenset({"/markets"}), "Polymarket"),
    ]
    h = _host(cfg.ollama_url)
    if h in LOOPBACK:  # el LLM solo puede ser local; un host remoto no entra en la lista
        reglas += [Regla(h, "POST", frozenset({"/api/chat"}), "LLM"),
                   Regla(h, "GET", frozenset({"/api/tags", "/api/version"}), "LLM")]
    return reglas


class TransporteListaBlanca(httpx.AsyncBaseTransport):
    def __init__(self, reglas: list[Regla], interno: httpx.AsyncBaseTransport | None = None,
                 al_bloquear: Callable[[dict[str, Any]], None] | None = None):
        self.reglas = reglas
        self.interno = interno or httpx.AsyncHTTPTransport()
        self.al_bloquear = al_bloquear

    def verificar(self, metodo: str, url: httpx.URL) -> Regla:
        host, ruta, metodo = (url.host or "").lower(), url.path, metodo.upper()
        for r in self.reglas:
            if r.host == host and r.metodo == metodo and ruta in r.rutas:
                return r
        evento = {"metodo": metodo, "host": host, "ruta": ruta,
                  "motivo": "solicitud fuera de la lista blanca (solo GET de datos públicos)"}
        log.critical("BLOQUEADO %s %s%s: posible intento de operación real", metodo, host, ruta)
        if self.al_bloquear:
            try:
                self.al_bloquear(evento)
            except Exception as e:  # la bitácora no debe impedir el bloqueo
                log.error("No se pudo registrar el bloqueo en la bitácora: %s", e)
        raise RealTradingBlockedError(
            f"Solicitud bloqueada: {metodo} {host}{ruta}. Este agente solo consulta datos públicos "
            f"con GET y nunca envía órdenes reales.")

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.verificar(request.method, request.url)
        return await self.interno.handle_async_request(request)

    async def aclose(self) -> None:
        await self.interno.aclose()


def crear_cliente(cfg, interno: httpx.AsyncBaseTransport | None = None,
                  al_bloquear: Callable[[dict[str, Any]], None] | None = None) -> httpx.AsyncClient:
    transporte = TransporteListaBlanca(reglas_desde_config(cfg), interno, al_bloquear)
    return httpx.AsyncClient(transport=transporte, timeout=cfg.timeout_s,
                             headers={"User-Agent": f"agente-ia-finanzas/{cfg.version}"})


async def get_json(cliente: httpx.AsyncClient, fuente: str, url: str, params: dict | None = None,
                   intentos: int = 3, espera_base: float = 0.5):
    """GET con reintentos limitados y espera creciente (0.5 s, 1 s, …). Errores 4xx no se reintentan."""
    ultimo = "sin respuesta"
    for i in range(intentos):
        try:
            r = await cliente.get(url, params=params)
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError as e:
                    raise ProveedorError(f"respuesta que no es JSON válido ({e})", fuente) from e
            ultimo = f"HTTP {r.status_code}"
            if r.status_code == 429:
                ultimo += " (límite de solicitudes)"
            elif r.status_code < 500:
                break  # error del cliente: reintentar no ayuda
        except httpx.TimeoutException:
            ultimo = "tiempo de espera agotado"
        except httpx.HTTPError as e:
            ultimo = f"{type(e).__name__}: {e}"
        log.warning("%s intento %d/%d falló: %s", fuente, i + 1, intentos, ultimo)
        if i < intentos - 1:
            await asyncio.sleep(espera_base * 2 ** i)
    raise ProveedorError(f"no disponible después de {intentos} intentos ({ultimo})", fuente)

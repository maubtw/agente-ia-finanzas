"""Rutas de datos de mercado (solo lectura) y bloqueo explícito de cualquier intento de orden real."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, Query, Request

from ..data import mexc, polymarket
from ..errors import RealTradingBlockedError
from .deps import cfg, cliente_http

router = APIRouter(prefix="/api")

TECNOLOGIAS = {
    "frontend": ["Vue 3", "TypeScript", "Vite"],
    "backend": ["Python 3.11+", "FastAPI", "httpx (lista blanca)", "SQLite", "Uvicorn"],
    "modelo": ["scikit-learn", "pandas", "NumPy", "joblib", "model card con SHA-256"],
    "ia": ["Ollama local", "Pydantic (validación de JSON)"],
    "fuentes": ["MEXC Spot API v3 (pública)", "Polymarket Gamma API (pública, informativa)"],
    "pruebas": ["pytest", "vue-tsc"],
}


@router.get("/health")
async def health():
    return {"estado": "ok", "version": cfg().version, "modo": cfg().modo}


@router.get("/version")
async def version():
    c = cfg()
    return {"nombre": c.nombre, "version": c.version, "modo": c.modo, "trading_real": c.trading_real,
            "tecnologias": TECNOLOGIAS}


@router.get("/mexc/ticker")
async def mexc_ticker(simbolo: str = "BTCUSDT", c: httpx.AsyncClient = Depends(cliente_http)):
    return await mexc.ticker_24h(c, simbolo)


@router.get("/mexc/velas")
async def mexc_velas(simbolo: str = "BTCUSDT", intervalo: str = "1d",
                     limite: int = Query(30, ge=1, le=500), c: httpx.AsyncClient = Depends(cliente_http)):
    return await mexc.velas(c, simbolo, intervalo, limite)


@router.get("/mexc/reglas")
async def mexc_reglas(simbolo: str = "BTCUSDT", c: httpx.AsyncClient = Depends(cliente_http)):
    """Tamaño mínimo y precisión del par (exchangeInfo); los respeta el PaperBroker."""
    return await mexc.reglas_par(c, simbolo)


@router.get("/polymarket/mercados")
async def polymarket_mercados(limite: int = Query(20, ge=1, le=100), busqueda: str = "",
                              c: httpx.AsyncClient = Depends(cliente_http)):
    """Mercados cripto abiertos de Polymarket. Solo informativo: el agente no opera ahí."""
    return await polymarket.mercados(c, limite, busqueda)


METODOS_ESCRITURA = ["POST", "PUT", "PATCH", "DELETE"]


@router.api_route("/mexc/{resto:path}", methods=METODOS_ESCRITURA, include_in_schema=False)
@router.api_route("/polymarket/{resto:path}", methods=METODOS_ESCRITURA, include_in_schema=False)
async def bloquear_escritura(request: Request, resto: str):
    """Cualquier intento de escribir hacia un exchange desde la API se rechaza con 403 y queda en bitácora."""
    request.app.state.almacen.registrar_evento(
        "operacion_real_bloqueada",
        {"metodo": request.method, "ruta": request.url.path, "origen": "api"}, "CRITICAL")
    raise RealTradingBlockedError(
        f"{request.method} {request.url.path} rechazado: este agente opera exclusivamente en simulación "
        f"y no envía órdenes reales.")

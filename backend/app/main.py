"""API del Agente IA Finanzas — agente de trading EXCLUSIVAMENTE en simulación (Paper).

Componentes (ver docs/SEGURIDAD.md):
    data/      proveedores MEXC y Polymarket (solo GET) y el único cliente HTTP con lista blanca
    features/  variables calculadas solo con información hasta t
    model/     modelo versionado con model card y hashes
    strategy/  reglas de entrada, salida e invalidación (las mismas en backtest y en vivo)
    risk/      motor de riesgo determinista
    broker/    PaperBroker (único broker que existe)
    ai/        gateway al LLM local (Ollama)
    engine/    ciclo del agente
    storage/   SQLite
    api/       rutas FastAPI
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from . import config as config_mod
from .api import agente as rutas_agente
from .api import mercado as rutas_mercado
from .api import modelo as rutas_modelo
from .config import verificar_arranque
from .data.http import crear_cliente
from .ai.gateway import GatewayLLM
from .engine.agente import ControlAgente
from .engine.ciclo import AgenteVivo
from .errors import AppError, ModeloError
from .model.registro import cargar as cargar_modelo
from .storage.db import Almacen

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("agente")

# Regla dura: si TRADING_MODE no es "paper" o hay claves de trading en el entorno, la app no se importa
# y uvicorn no arranca.
verificar_arranque(config_mod.config)


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    cfg = config_mod.config
    verificar_arranque(cfg)
    app.state.almacen = Almacen(cfg.db_path)
    app.state.control = ControlAgente(app.state.almacen)

    def al_bloquear(evento: dict) -> None:
        app.state.almacen.registrar_evento("operacion_real_bloqueada", {**evento, "origen": "cliente_http"}, "CRITICAL")

    app.state.http = crear_cliente(cfg, al_bloquear=al_bloquear)
    app.state.modelo, app.state.modelo_error = None, None
    try:
        app.state.modelo = cargar_modelo(cfg.modelo_dir)
    except ModeloError as e:
        # El backend sigue sirviendo datos de mercado; /api/pronostico responderá 503 con este motivo.
        app.state.modelo_error = e.mensaje
        log.error("Modelo no cargado: %s", e.mensaje)
    app.state.gateway = GatewayLLM(app.state.http, cfg.ollama_url, cfg.ollama_modelo, cfg.llm_timeout_s)
    app.state.agente = AgenteVivo(app.state.almacen, app.state.control, app.state.http, app.state.modelo,
                                  app.state.gateway)
    app.state.almacen.registrar_evento("arranque", {"version": cfg.version, "modo": cfg.modo,
                                                    "modelo": app.state.modelo_error or "cargado",
                                                    "estado_agente": app.state.control.estado})
    # El bucle solo actúa si el agente está "activo"; el estado se recupera de SQLite tras un reinicio.
    tarea = asyncio.create_task(app.state.agente.bucle(cfg.ciclo_s))
    yield
    tarea.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await tarea
    await app.state.http.aclose()
    app.state.almacen.cerrar()


app = FastAPI(title=config_mod.config.nombre, version=config_mod.config.version, lifespan=ciclo_de_vida,
              description="Agente de trading académico que opera EXCLUSIVAMENTE en simulación (Paper). "
                          "Solo consulta datos públicos con GET; no existe ninguna ruta de órdenes reales.")
app.add_middleware(CORSMiddleware, allow_origins=config_mod.config.origenes_cors,
                   allow_methods=["GET", "POST", "PUT"], allow_headers=["X-API-Key", "Content-Type"])


@app.exception_handler(AppError)
async def _app_error(_: Request, e: AppError):
    if e.status >= 500:
        log.error("%s [%s]: %s", e.fuente, e.codigo, e.mensaje)
    return JSONResponse(status_code=e.status, content=e.cuerpo())


@app.exception_handler(HTTPException)
async def _http_error(_: Request, e: HTTPException):
    codigos = {404: "NO_ENCONTRADO", 405: "METODO_NO_PERMITIDO"}
    return JSONResponse(status_code=e.status_code,
                        content={"error": str(e.detail), "codigo": codigos.get(e.status_code, "ERROR_HTTP"),
                                 "fuente": "backend"})


@app.exception_handler(RequestValidationError)
@app.exception_handler(ValidationError)
async def _validacion(_: Request, e: RequestValidationError | ValidationError):
    detalles = "; ".join(f"{'.'.join(str(x) for x in err.get('loc', []))}: {err.get('msg')}" for err in e.errors())
    return JSONResponse(status_code=422, content={"error": f"Entrada inválida: {detalles}",
                                                  "codigo": "ENTRADA_INVALIDA", "fuente": "backend"})


app.include_router(rutas_mercado.router)
app.include_router(rutas_modelo.router)
app.include_router(rutas_agente.router)

"""API del Agente IA Finanzas — v0.2 (datos de mercado y pronóstico del modelo de la práctica)."""
from __future__ import annotations

import datetime as dt
import logging
import secrets
from contextlib import asynccontextmanager
from typing import AsyncIterator, Callable

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import config
from .errors import EntradaInvalidaError, ProveedorError
from .modelo import DIA_MS, DatosInsuficientesError, ModeloCargado, ModeloError
from .modelo import cargar as cargar_modelo
from .modelo import construir_entrada
from .providers import mexc, polymarket

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("agente")

TECNOLOGIAS = {
    "frontend": ["Vue 3", "TypeScript", "Vite"],
    "backend": ["Python 3.11+", "FastAPI", "httpx", "Uvicorn"],
    "modelo": ["scikit-learn", "NumPy", "joblib", "contrato de variables con SHA-256"],
    "fuentes": ["MEXC Spot API v3 (pública)", "Polymarket Gamma API (pública)"],
    "pruebas": ["pytest", "vue-tsc"],
}


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=config.timeout_s, headers={"User-Agent": f"agente-ia-finanzas/{config.version}"})
    app.state.modelo, app.state.modelo_error = None, None
    try:
        app.state.modelo = cargar_modelo(config.modelo_dir)
    except ModeloError as e:
        # El backend sigue sirviendo datos de mercado; /api/pronostico responderá 503 con este motivo.
        app.state.modelo_error = str(e)
        log.error("Modelo no cargado: %s", e)
    yield
    await app.state.http.aclose()


app = FastAPI(title=config.nombre, version=config.version, lifespan=ciclo_de_vida,
              description="Backend del agente. v0.2: datos de MEXC y Polymarket en solo lectura y "
                          "pronóstico del siguiente día con el modelo versionado de la práctica.")
app.add_middleware(CORSMiddleware, allow_origins=config.origenes_cors, allow_methods=["GET"],
                   allow_headers=["X-API-Key"])


async def cliente_http(request: Request) -> AsyncIterator[httpx.AsyncClient]:
    yield request.app.state.http


def _validar_clave(recibida: str | None, esperada: str, variable: str) -> None:
    if not esperada:
        raise HTTPException(503, f"{variable} no configurada en el servidor")
    if not recibida or not secrets.compare_digest(recibida, esperada):
        raise HTTPException(401, "API key ausente o incorrecta")


def requiere_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Protege rutas de control. La clave vive solo en el servidor (BACKEND_API_KEY)."""
    _validar_clave(x_api_key, config.api_key, "BACKEND_API_KEY")


def requiere_clave_modelo(x_api_key: str | None = Header(default=None)) -> None:
    """Clave exclusiva para verificar el modelo (MODELO_API_KEY). No sirve para rutas de control."""
    _validar_clave(x_api_key, config.modelo_api_key, "MODELO_API_KEY")


def modelo_actual(request: Request) -> ModeloCargado:
    modelo = getattr(request.app.state, "modelo", None)
    if modelo is None:
        motivo = getattr(request.app.state, "modelo_error", None) or "el modelo no se ha cargado"
        raise HTTPException(503, f"Modelo no disponible: {motivo}")
    return modelo


@app.exception_handler(ProveedorError)
async def _proveedor(_: Request, e: ProveedorError):
    return JSONResponse(status_code=e.status, content={"error": e.mensaje, "fuente": e.fuente})


@app.exception_handler(DatosInsuficientesError)
async def _datos(_: Request, e: DatosInsuficientesError):
    return JSONResponse(status_code=422, content={"error": str(e), "fuente": "MEXC"})


@app.exception_handler(ModeloError)
async def _modelo(_: Request, e: ModeloError):
    log.error("Falla del modelo: %s", e)
    return JSONResponse(status_code=500, content={"error": f"Falla del modelo: {e}"})


@app.exception_handler(EntradaInvalidaError)
async def _entrada(_: Request, e: EntradaInvalidaError):
    return JSONResponse(status_code=422, content={"error": str(e)})


@app.get("/api/health")
async def health():
    return {"estado": "ok", "version": config.version}


@app.get("/api/version")
async def version():
    return {"nombre": config.nombre, "version": config.version, "modo": "paper",
            "trading_real": config.trading_real, "tecnologias": TECNOLOGIAS}


@app.get("/api/mexc/ticker")
async def mexc_ticker(simbolo: str = "BTCUSDT", c: httpx.AsyncClient = Depends(cliente_http)):
    return await mexc.ticker_24h(c, simbolo)


@app.get("/api/mexc/velas")
async def mexc_velas(simbolo: str = "BTCUSDT", intervalo: str = "1d",
                     limite: int = Query(30, ge=1, le=1000), c: httpx.AsyncClient = Depends(cliente_http)):
    return await mexc.velas(c, simbolo, intervalo, limite)


@app.get("/api/polymarket/mercados")
async def polymarket_mercados(limite: int = Query(20, ge=1, le=100), busqueda: str = "",
                              c: httpx.AsyncClient = Depends(cliente_http)):
    """Mercados abiertos de Polymarket, solo de la categoría cripto, ordenados por volumen."""
    return await polymarket.mercados(c, limite, busqueda)


@app.get("/api/control/estado", dependencies=[Depends(requiere_api_key)])
async def control_estado():
    """Ruta protegida de ejemplo; en versiones siguientes iniciar/pausar/detener vivirán aquí."""
    return {"agente": "detenido", "trading_real": config.trading_real}


@app.get("/api/modelo/estado")
async def modelo_estado(request: Request):
    """Qué modelo está cargado (o por qué no). Público: no expone archivos ni claves."""
    modelo = getattr(request.app.state, "modelo", None)
    if modelo is None:
        return {"cargado": False, "motivo": getattr(request.app.state, "modelo_error", None)}
    return {"cargado": True, **modelo.resumen()}


@app.get("/api/modelo/verificar", dependencies=[Depends(requiere_clave_modelo)])
async def modelo_verificar(modelo: ModeloCargado = Depends(modelo_actual)):
    """Repite el caso de prueba del contrato y revisa los hashes en disco. Requiere MODELO_API_KEY."""
    return {"version": modelo.contrato["version"], **modelo.autoverificar()}


@app.get("/api/pronostico")
async def pronostico(simbolo: str = "BTCUSDT", modelo: ModeloCargado = Depends(modelo_actual),
                     c: httpx.AsyncClient = Depends(cliente_http)):
    """Rendimiento estimado del siguiente día con velas diarias cerradas. No genera órdenes."""
    s = mexc.validar_simbolo(simbolo)
    if s != modelo.contrato["simbolo"]:
        raise EntradaInvalidaError(f"El modelo {modelo.contrato['version']} solo pronostica "
                                   f"{modelo.contrato['simbolo']}; se pidió {s}")
    # Margen de 2 velas: la del día en curso (abierta) se descarta en construir_entrada.
    datos = await mexc.velas(c, s, "1d", modelo.n_rezagos + 3)
    entrada = construir_entrada(datos["velas"], modelo.n_rezagos)
    y = modelo.predecir(entrada["x"])
    p_t = entrada["precio_t"]
    emision = dt.datetime.fromtimestamp(entrada["apertura_t_ms"] / 1000, tz=dt.timezone.utc).date()
    return {
        "simbolo": s,
        "modelo": {"version": modelo.contrato["version"], "tipo": modelo.contrato["tipo"],
                   "sintetico": modelo.contrato["sintetico"]},
        "fecha_emision": emision.isoformat(),                       # cierre del día t (UTC)
        "fecha_objetivo": (emision + dt.timedelta(milliseconds=DIA_MS)).isoformat(),  # cierre de t+1
        "precio_cierre_t": p_t,
        "rendimiento_estimado": y,
        "precio_estimado": p_t * (1 + y),
        "direccion": "sube" if y > 0 else "baja" if y < 0 else "sin cambio",
        "referencia_cero": {"rendimiento": 0.0, "precio": p_t},
        "entrada": {"n_rezagos": modelo.n_rezagos, "desde": entrada["primera_fecha_precio"],
                    "hasta": entrada["ultima_fecha_precio"], "rendimientos": entrada["x"].tolist()},
        "trading_real": config.trading_real,
        "aviso": "Pronóstico académico en modo Paper; no es recomendación de inversión.",
    }

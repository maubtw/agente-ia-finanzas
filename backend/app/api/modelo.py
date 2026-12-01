"""Rutas del modelo de pronóstico."""
from __future__ import annotations

import datetime as dt

import httpx
from fastapi import APIRouter, Depends, Request

from ..data import mexc
from ..errors import EntradaInvalidaError
from ..model.registro import DIA_MS, ModeloCargado, construir_entrada
from .deps import cfg, cliente_http, modelo_actual, requiere_clave_modelo

router = APIRouter(prefix="/api")


@router.get("/modelo/estado")
async def modelo_estado(request: Request):
    """Qué modelo está cargado (o por qué no). Público: no expone archivos ni claves."""
    modelo = getattr(request.app.state, "modelo", None)
    if modelo is None:
        return {"cargado": False, "motivo": getattr(request.app.state, "modelo_error", None)}
    return {"cargado": True, **modelo.resumen()}


@router.get("/modelo/verificar", dependencies=[Depends(requiere_clave_modelo)])
async def modelo_verificar(modelo: ModeloCargado = Depends(modelo_actual)):
    """Repite el caso de prueba del contrato y revisa los hashes en disco. Requiere MODELO_API_KEY."""
    return {"version": modelo.contrato["version"], **modelo.autoverificar()}


@router.get("/pronostico")
async def pronostico(simbolo: str = "BTCUSDT", modelo: ModeloCargado = Depends(modelo_actual),
                     c: httpx.AsyncClient = Depends(cliente_http)):
    """Rendimiento estimado del siguiente día con velas diarias cerradas. No genera órdenes."""
    s = mexc.validar_simbolo(simbolo)
    if s != modelo.contrato["simbolo"]:
        raise EntradaInvalidaError(f"El modelo {modelo.contrato['version']} solo pronostica "
                                   f"{modelo.contrato['simbolo']}; se pidió {s}", "modelo")
    datos = await mexc.velas(c, s, "1d", modelo.n_rezagos + 3)
    entrada = construir_entrada(datos["velas"], modelo.n_rezagos)
    y = modelo.predecir(entrada["x"])
    p_t = entrada["precio_t"]
    emision = dt.datetime.fromtimestamp(entrada["apertura_t_ms"] / 1000, tz=dt.timezone.utc).date()
    return {
        "simbolo": s,
        "modelo": {"version": modelo.contrato["version"], "tipo": modelo.contrato["tipo"],
                   "sintetico": modelo.contrato["sintetico"]},
        "fecha_emision": emision.isoformat(),
        "fecha_objetivo": (emision + dt.timedelta(milliseconds=DIA_MS)).isoformat(),
        "precio_cierre_t": p_t,
        "rendimiento_estimado": y,
        "precio_estimado": p_t * (1 + y),
        "direccion": "sube" if y > 0 else "baja" if y < 0 else "sin cambio",
        "referencia_cero": {"rendimiento": 0.0, "precio": p_t},
        "entrada": {"n_rezagos": modelo.n_rezagos, "desde": entrada["primera_fecha_precio"],
                    "hasta": entrada["ultima_fecha_precio"], "rendimientos": entrada["x"].tolist()},
        "trading_real": cfg().trading_real,
        "aviso": "Pronóstico académico en modo Paper; no es recomendación de inversión.",
    }

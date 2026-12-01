"""Rutas del modelo de pronóstico."""
from __future__ import annotations

import datetime as dt

import httpx
from fastapi import APIRouter, Depends, Request

from ..data import mexc
from ..errors import EntradaInvalidaError
from ..features.indicadores import fila_actual
from ..model.registro import ModeloCargado
from .deps import cfg, cliente_http, modelo_actual, requiere_clave_modelo

router = APIRouter(prefix="/api")
VELAS_EN_VIVO = 60  # margen amplio sobre las 21 necesarias; la abierta se descarta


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
    return {"version": modelo.version, **modelo.autoverificar()}


@router.get("/pronostico")
async def pronostico(simbolo: str = "BTCUSDT", modelo: ModeloCargado = Depends(modelo_actual),
                     c: httpx.AsyncClient = Depends(cliente_http)):
    """Rendimiento estimado del siguiente día con velas diarias CERRADAS. No genera órdenes."""
    s = mexc.validar_simbolo(simbolo)
    if s != modelo.card["simbolo"]:
        raise EntradaInvalidaError(f"El modelo {modelo.version} solo pronostica {modelo.card['simbolo']}; "
                                   f"se pidió {s}", "modelo")
    datos = await mexc.velas(c, s, "1d", VELAS_EN_VIVO)
    f = fila_actual(datos["velas"])  # descarta la vela abierta y exige días consecutivos
    y = modelo.predecir(f["x"])
    emision = dt.date.fromisoformat(f["fecha"])
    return {
        "simbolo": s,
        "modelo": {"version": modelo.version, "tipo": modelo.card["tipo"], "estimador": modelo.card.get("estimador"),
                   "sintetico": modelo.card["sintetico"]},
        "fecha_emision": f["fecha"],
        "fecha_objetivo": (emision + dt.timedelta(days=1)).isoformat(),
        "precio_cierre_t": f["close"],
        "rendimiento_estimado": y,
        "precio_estimado": f["close"] * (1 + y),
        "direccion": "sube" if y > 0 else "baja" if y < 0 else "sin cambio",
        "referencia_cero": {"rendimiento": 0.0, "precio": f["close"]},
        "variables": f["variables"],
        "indicadores": {"sma20": f["sma20"], "atr14": f["atr14"]},
        "entrada": {"n_variables": modelo.n_variables, "rendimientos": f["x"][:20].tolist(),
                    "hasta": f["fecha"]},
        "trading_real": cfg().trading_real,
        "aviso": "Pronóstico académico en modo Paper; no es recomendación de inversión.",
    }

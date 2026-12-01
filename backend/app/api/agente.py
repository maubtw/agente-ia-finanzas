"""Rutas de control del agente. Las que cambian algo exigen X-API-Key."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..engine.agente import ControlAgente
from ..risk.limites import CambioLimites
from .deps import almacen, cfg, requiere_api_key

router = APIRouter(prefix="/api/agente")


def control(request: Request) -> ControlAgente:
    return request.app.state.control


@router.get("/estado")
async def estado(ctl: ControlAgente = Depends(control)):
    """Estado público (solo lectura): no expone claves."""
    return {"estado": ctl.estado, "modo": cfg().modo, "trading_real": cfg().trading_real,
            "limites": ctl.limites().model_dump()}


@router.post("/iniciar", dependencies=[Depends(requiere_api_key)])
async def iniciar(ctl: ControlAgente = Depends(control)):
    return ctl.cambiar("iniciar")


@router.post("/pausar", dependencies=[Depends(requiere_api_key)])
async def pausar(ctl: ControlAgente = Depends(control)):
    return ctl.cambiar("pausar")


@router.post("/detener", dependencies=[Depends(requiere_api_key)])
async def detener(ctl: ControlAgente = Depends(control)):
    return ctl.cambiar("detener")


@router.get("/config")
async def leer_config(ctl: ControlAgente = Depends(control)):
    return {"limites": ctl.limites().model_dump(), "modo": cfg().modo, "editable_con": "PUT + X-API-Key"}


@router.put("/config", dependencies=[Depends(requiere_api_key)])
async def cambiar_config(cambio: CambioLimites, ctl: ControlAgente = Depends(control)):
    nuevos = cambio.aplicar(ctl.limites())
    ctl.guardar_limites(nuevos)
    return {"limites": nuevos.model_dump()}


@router.get("/bitacora")
async def bitacora(limite: int = Query(50, ge=1, le=500), tipo: str | None = None, alm=Depends(almacen)):
    return {"eventos": alm.eventos(limite, tipo)}

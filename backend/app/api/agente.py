"""Rutas del agente: control (con X-API-Key), estado, decisiones reconstruibles, IA y backtest."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request

from ..engine.agente import ControlAgente
from ..engine.ciclo import AgenteVivo
from ..errors import AppError
from ..risk.limites import CambioLimites
from .deps import almacen, cfg, requiere_api_key

router = APIRouter(prefix="/api")


def control(request: Request) -> ControlAgente:
    return request.app.state.control


def agente(request: Request) -> AgenteVivo:
    return request.app.state.agente


# ---- estado y control ---------------------------------------------------------------------------

@router.get("/agente/estado")
async def estado(ctl: ControlAgente = Depends(control), ag: AgenteVivo = Depends(agente)):
    """Estado público (solo lectura): portafolio Paper, posición, SL/TP vigentes y estado de riesgo."""
    return {"estado": ctl.estado, "modo": cfg().modo, "trading_real": cfg().trading_real,
            "limites": ctl.limites().model_dump(), "portafolio": ag.resumen()}


@router.post("/agente/iniciar", dependencies=[Depends(requiere_api_key)])
async def iniciar(ctl: ControlAgente = Depends(control)):
    return ctl.cambiar("iniciar")


@router.post("/agente/pausar", dependencies=[Depends(requiere_api_key)])
async def pausar(ctl: ControlAgente = Depends(control)):
    return ctl.cambiar("pausar")


@router.post("/agente/detener", dependencies=[Depends(requiere_api_key)])
async def detener(ctl: ControlAgente = Depends(control), ag: AgenteVivo = Depends(agente)):
    """Detiene el agente; si hay posición Paper abierta se cierra (DETENCION_MANUAL) para no dejarla sin vigilancia."""
    nuevo = ctl.cambiar("detener")
    return {**nuevo, "liquidacion": ag.detener_y_liquidar()}


@router.post("/agente/ciclo", dependencies=[Depends(requiere_api_key)])
async def ciclo(ag: AgenteVivo = Depends(agente)):
    """Ejecuta un ciclo ahora (idempotente: una vela ya procesada no se vuelve a procesar)."""
    return await ag.ejecutar_ciclo()


@router.post("/agente/kill-switch/restablecer", dependencies=[Depends(requiere_api_key)])
async def restablecer_kill_switch(ag: AgenteVivo = Depends(agente)):
    ag.restablecer_kill_switch()
    return {"kill_switch": False}


@router.get("/agente/config")
async def leer_config(ctl: ControlAgente = Depends(control)):
    return {"limites": ctl.limites().model_dump(), "modo": cfg().modo, "editable_con": "PUT + X-API-Key"}


@router.put("/agente/config", dependencies=[Depends(requiere_api_key)])
async def cambiar_config(cambio: CambioLimites, ctl: ControlAgente = Depends(control)):
    nuevos = cambio.aplicar(ctl.limites())
    ctl.guardar_limites(nuevos)
    return {"limites": nuevos.model_dump()}


@router.get("/agente/bitacora")
async def bitacora(limite: int = Query(50, ge=1, le=500), tipo: str | None = None, alm=Depends(almacen)):
    return {"eventos": alm.eventos(limite, tipo)}


@router.get("/agente/operaciones")
async def operaciones(limite: int = Query(200, ge=1, le=1000), alm=Depends(almacen)):
    return {"operaciones": alm.operaciones(limite)}


@router.get("/agente/rechazos")
async def rechazos(limite: int = Query(100, ge=1, le=1000), alm=Depends(almacen)):
    """Cada verificación de riesgo rechazada, con su motivo."""
    return {"rechazos": alm.rechazos(limite)}


# ---- decisiones ---------------------------------------------------------------------------------

@router.get("/decisiones")
async def decisiones(limite: int = Query(50, ge=1, le=500), alm=Depends(almacen)):
    filas = alm.decisiones(limite)
    return {"decisiones": [{
        "id": d["id"], "vela_fecha": d["vela_fecha"], "creado": d["creado"], "accion_final": d["accion_final"],
        "propuesta": (d.get("propuesta") or {}).get("accion"), "motivo": (d.get("propuesta") or {}).get("motivo"),
        "llm": (d.get("validacion") or {}).get("decision"), "llm_valido": (d.get("validacion") or {}).get("valida"),
        "politica": (d.get("validacion") or {}).get("politica"), "latencia_ms": d.get("latencia_ms"),
        "errores": d.get("errores"), "version_modelo": d.get("version_modelo"),
    } for d in filas]}


@router.get("/decisiones/{did}")
async def decision(did: int, alm=Depends(almacen)):
    """Reconstruye la decisión completa: entradas exactas, prompt, respuesta cruda, validación,
    propuesta, cada verificación de riesgo, acción final, orden Paper, ejecuciones, latencia y errores."""
    d = alm.decision(did)
    if d is None:
        raise AppError(f"No existe la decisión {did}", "agente", 404, "NO_ENCONTRADO")
    if d.get("prompt"):
        d["prompt"] = json.loads(d["prompt"])
    return d


# ---- IA ----------------------------------------------------------------------------------------

@router.get("/ia/estado")
async def ia_estado(request: Request):
    ok, motivo = await request.app.state.gateway.disponible()
    return {"disponible": ok, "motivo": motivo, "modelo": cfg().ollama_modelo, "proveedor": "Ollama (local)"}


# ---- backtest ------------------------------------------------------------------------------------

@router.get("/backtest")
async def backtest():
    """Resultados del backtest en TE (reports/backtest_TE.json) y, si existe, la comparación con LLM."""
    ruta = cfg().reportes_dir / "backtest_TE.json"
    if not ruta.is_file():
        raise AppError("No hay resultados de backtest. Ejecute: cd backend && python -m scripts.backtest --evaluar-te",
                       "backtest", 404, "SIN_BACKTEST")
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    llm = cfg().reportes_dir / "backtest_TE_llm.json"
    if llm.is_file():
        datos["comparacion_llm"] = json.loads(llm.read_text(encoding="utf-8"))
    return datos

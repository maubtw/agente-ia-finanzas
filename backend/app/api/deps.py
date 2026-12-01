"""Dependencias compartidas por las rutas: cliente HTTP, almacén, autenticación y modelo."""
from __future__ import annotations

import secrets
from typing import AsyncIterator

import httpx
from fastapi import Header, Request

from .. import config as config_mod
from ..errors import ModeloError, NoAutorizadoError, AppError
from ..storage.db import Almacen


def cfg():
    """Configuración vigente (se lee del módulo para que las pruebas puedan sustituirla)."""
    return config_mod.config


async def cliente_http(request: Request) -> AsyncIterator[httpx.AsyncClient]:
    yield request.app.state.http


def almacen(request: Request) -> Almacen:
    return request.app.state.almacen


def _validar_clave(request: Request, recibida: str | None, esperada: str, variable: str, ruta: str) -> None:
    if not esperada:
        raise AppError(f"{variable} no está configurada en el servidor; las rutas de control quedan cerradas",
                       "seguridad", 503, "CLAVE_NO_CONFIGURADA")
    if not recibida or not secrets.compare_digest(recibida.encode(), esperada.encode()):
        alm = getattr(request.app.state, "almacen", None)
        if alm is not None:
            alm.registrar_evento("acceso_denegado", {"ruta": ruta, "motivo": "API key ausente o incorrecta"}, "WARNING")
        raise NoAutorizadoError("API key ausente o incorrecta (encabezado X-API-Key)", "seguridad")


def requiere_api_key(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """Protege iniciar, pausar, detener, config y ciclo. La clave vive solo en el servidor."""
    _validar_clave(request, x_api_key, cfg().api_key, "BACKEND_API_KEY", request.url.path)


def requiere_clave_modelo(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """Clave exclusiva para verificar el modelo (MODELO_API_KEY). No sirve para rutas de control."""
    _validar_clave(request, x_api_key, cfg().modelo_api_key, "MODELO_API_KEY", request.url.path)


def modelo_actual(request: Request):
    modelo = getattr(request.app.state, "modelo", None)
    if modelo is None:
        motivo = getattr(request.app.state, "modelo_error", None) or "el modelo no se ha cargado"
        raise ModeloError(f"Modelo no disponible: {motivo}")
    return modelo

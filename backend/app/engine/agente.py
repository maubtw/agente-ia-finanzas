"""Estado de control del agente Paper: detenido → activo ⇄ pausado → detenido.

El ciclo diario (una decisión por vela cerrada) se conecta en engine/ciclo.py. Aquí solo
vive la máquina de estados, persistida en SQLite para sobrevivir reinicios.
"""
from __future__ import annotations

from ..errors import AgenteError
from ..risk.limites import LimitesRiesgo
from ..storage.db import Almacen, ahora_iso

ESTADOS = ("detenido", "activo", "pausado")
TRANSICIONES = {
    "iniciar": ({"detenido", "pausado"}, "activo"),
    "pausar": ({"activo"}, "pausado"),
    "detener": ({"activo", "pausado"}, "detenido"),
}


class ControlAgente:
    def __init__(self, almacen: Almacen):
        self.almacen = almacen

    @property
    def estado(self) -> str:
        e = self.almacen.leer_estado("agente")
        return e["estado"] if e else "detenido"

    def cambiar(self, accion: str, origen: str = "api") -> dict:
        if accion not in TRANSICIONES:
            raise AgenteError(f"Acción '{accion}' desconocida")
        desde, hacia = TRANSICIONES[accion]
        actual = self.estado
        if actual not in desde:
            raise AgenteError(f"No se puede {accion} un agente {actual}. Permitido desde: {', '.join(sorted(desde))}")
        nuevo = {"estado": hacia, "desde": ahora_iso(), "ultima_accion": accion}
        self.almacen.guardar_estado("agente", nuevo)
        self.almacen.registrar_evento("control", {"accion": accion, "de": actual, "a": hacia, "origen": origen})
        return nuevo

    def limites(self) -> LimitesRiesgo:
        guardados = self.almacen.leer_estado("limites")
        return LimitesRiesgo(**guardados) if guardados else LimitesRiesgo()

    def guardar_limites(self, limites: LimitesRiesgo) -> None:
        anteriores = self.limites()
        self.almacen.guardar_estado("limites", limites.model_dump())
        self.almacen.registrar_evento("config_riesgo", {"antes": anteriores.model_dump(), "despues": limites.model_dump()})

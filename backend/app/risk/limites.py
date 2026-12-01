"""Límites de riesgo. Viven en el servidor; la UI solo los muestra.

Solo se pueden cambiar con PUT /api/agente/config y X-API-Key, y siempre dentro de rangos
acotados: ningún cambio puede apagar un control, habilitar apalancamiento (exposición > 100 %)
ni permitir más de una posición abierta. La justificación de cada valor está en docs/RIESGO.md.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class LimitesRiesgo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    riesgo_por_operacion: float = Field(0.01, ge=0.001, le=0.02,
                                        description="Fracción del patrimonio que se arriesga hasta el stop loss")
    exposicion_maxima: float = Field(1.0, gt=0, le=1.0, description="Fracción máxima del efectivo (sin apalancamiento)")
    perdida_diaria_maxima: float = Field(0.03, ge=0.005, le=0.05, description="Pérdida diaria que bloquea entradas")
    drawdown_maximo: float = Field(0.15, ge=0.05, le=0.25, description="Caída desde el máximo que activa el kill switch")
    max_posiciones: int = Field(1, ge=1, le=1, description="Posiciones abiertas simultáneas")
    relacion_tp_sl_minima: float = Field(1.5, ge=1.0, le=5.0, description="(TP − entrada) / (entrada − SL) mínima")
    confianza_minima_llm: float = Field(0.6, ge=0.5, le=0.95, description="Confianza mínima del LLM para confirmar")


class CambioLimites(BaseModel):
    """Cuerpo de PUT /api/agente/config: solo los campos que se quieren cambiar."""
    model_config = ConfigDict(extra="forbid")

    riesgo_por_operacion: float | None = None
    exposicion_maxima: float | None = None
    perdida_diaria_maxima: float | None = None
    drawdown_maximo: float | None = None
    relacion_tp_sl_minima: float | None = None
    confianza_minima_llm: float | None = None

    def aplicar(self, actuales: LimitesRiesgo) -> LimitesRiesgo:
        datos = actuales.model_dump() | self.model_dump(exclude_none=True)
        return LimitesRiesgo(**datos)  # vuelve a validar rangos

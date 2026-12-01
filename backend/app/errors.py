"""Errores tipados del backend.

Toda falla controlada hereda de AppError y se responde con el mismo formato JSON:
    {"error": "<mensaje útil>", "codigo": "<CODIGO_ESTABLE>", "fuente": "<MEXC|Polymarket|modelo|…>"}
"""
from __future__ import annotations


class AppError(Exception):
    """Base de los errores controlados. `codigo` es estable para la UI y las pruebas."""

    status: int = 500
    codigo: str = "ERROR_INTERNO"
    fuente_defecto: str = "backend"

    def __init__(self, mensaje: str, fuente: str | None = None, status: int | None = None,
                 codigo: str | None = None):
        self.mensaje = mensaje
        self.fuente = fuente or self.fuente_defecto
        if status is not None:
            self.status = status
        if codigo is not None:
            self.codigo = codigo
        super().__init__(f"{self.fuente}: {mensaje}")

    def cuerpo(self) -> dict:
        return {"error": self.mensaje, "codigo": self.codigo, "fuente": self.fuente}


class ProveedorError(AppError):
    """Una fuente externa (MEXC, Polymarket) no respondió bien después de los reintentos."""
    status, codigo = 502, "FUENTE_NO_DISPONIBLE"


class EntradaInvalidaError(AppError):
    """Parámetro rechazado por validación (símbolo, intervalo o valor fuera de rango)."""
    status, codigo = 422, "ENTRADA_INVALIDA"


class DatosInsuficientesError(AppError):
    """Las velas disponibles no permiten calcular las variables del modelo."""
    status, codigo, fuente_defecto = 422, "DATOS_INSUFICIENTES", "MEXC"


class ModeloError(AppError):
    """El modelo o su contrato no son válidos; el pronóstico no se puede emitir."""
    status, codigo, fuente_defecto = 503, "MODELO_NO_DISPONIBLE", "modelo"


class NoAutorizadoError(AppError):
    """Falta la API key o es incorrecta en una ruta de control."""
    status, codigo = 401, "NO_AUTORIZADO"


class RealTradingBlockedError(AppError):
    """Se intentó una solicitud fuera de la lista blanca (p. ej. un POST o una ruta de órdenes).

    El agente opera EXCLUSIVAMENTE en simulación: cualquier intento de operación real se
    bloquea antes de salir a la red, se registra en la bitácora y se responde 403.
    """
    status, codigo, fuente_defecto = 403, "OPERACION_REAL_BLOQUEADA", "seguridad"


class LLMError(AppError):
    """El LLM local no respondió, excedió el tiempo o devolvió algo inválido."""
    status, codigo, fuente_defecto = 503, "LLM_NO_DISPONIBLE", "LLM"


class AgenteError(AppError):
    """Transición de estado no permitida o ciclo del agente fallido."""
    status, codigo, fuente_defecto = 409, "AGENTE_CONFLICTO", "agente"


class ModoNoPermitidoError(RuntimeError):
    """El backend se niega a arrancar: solo existe el modo 'paper'."""

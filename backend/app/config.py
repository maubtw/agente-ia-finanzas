"""Configuración del backend. Los secretos solo viven en variables de entorno del servidor.

Regla dura: el agente opera EXCLUSIVAMENTE en simulación (Paper). Si TRADING_MODE trae otro
valor, o si aparecen claves de trading de un exchange en el entorno, el backend no arranca.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ModoNoPermitidoError

RAIZ = Path(__file__).resolve().parents[2]
MODO_PERMITIDO = "paper"
# Variables que solo tendrían sentido para operar en real. Su sola presencia detiene el arranque.
VARIABLES_PROHIBIDAS = ("MEXC_API_KEY", "MEXC_SECRET_KEY", "MEXC_API_SECRET", "EXCHANGE_API_KEY",
                        "EXCHANGE_SECRET")


def _leer_version() -> str:
    try:
        return (RAIZ / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0-desconocida"


def _ruta(variable: str, defecto: str) -> Path:
    ruta = Path(os.getenv(variable, defecto)).expanduser()
    return ruta if ruta.is_absolute() else RAIZ / ruta


def _lista(valor: str) -> list[str]:
    return [v.strip() for v in valor.split(",") if v.strip()]


def _float(variable: str, defecto: float) -> float:
    crudo = os.getenv(variable)
    if crudo is None or crudo == "":
        return defecto
    try:
        return float(crudo)
    except ValueError as e:
        raise ModoNoPermitidoError(f"{variable}='{crudo}' no es un número válido") from e


@dataclass(frozen=True)
class Config:
    nombre: str = "Agente IA Finanzas"
    version: str = field(default_factory=_leer_version)
    trading_mode: str = field(default_factory=lambda: os.getenv("TRADING_MODE", MODO_PERMITIDO).strip().lower())
    mexc_url: str = field(default_factory=lambda: os.getenv("MEXC_BASE_URL", "https://api.mexc.com"))
    polymarket_url: str = field(
        default_factory=lambda: os.getenv("POLYMARKET_GAMMA_URL", "https://gamma-api.polymarket.com"))
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"))
    ollama_modelo: str = field(default_factory=lambda: os.getenv("OLLAMA_MODELO", "qwen2.5:3b"))
    llm_timeout_s: float = field(default_factory=lambda: _float("LLM_TIMEOUT_S", 60.0))
    simbolos_permitidos: list[str] = field(
        default_factory=lambda: _lista(os.getenv("MEXC_SIMBOLOS_PERMITIDOS", "BTCUSDT,ETHUSDT")))
    origenes_cors: list[str] = field(
        default_factory=lambda: _lista(os.getenv("CORS_ORIGINS", "http://localhost:5173")))
    api_key: str = field(default_factory=lambda: os.getenv("BACKEND_API_KEY", ""))
    # Clave exclusiva para verificar el modelo (/api/modelo/verificar); no abre ninguna otra ruta.
    modelo_api_key: str = field(default_factory=lambda: os.getenv("MODELO_API_KEY", ""))
    modelo_dir: Path = field(default_factory=lambda: _ruta("MODELO_DIR", "backend/modelos/btcusdt-1d-v2"))
    db_path: Path = field(default_factory=lambda: _ruta("DB_PATH", "backend/datos_agente.sqlite3"))
    reportes_dir: Path = field(default_factory=lambda: _ruta("REPORTES_DIR", "reports"))
    timeout_s: float = field(default_factory=lambda: _float("HTTP_TIMEOUT_S", 10.0))
    ciclo_s: float = field(default_factory=lambda: _float("CICLO_SEGUNDOS", 300.0))
    # Regla del protocolo: nunca se envían órdenes reales. No es configurable.
    trading_real: bool = False

    @property
    def modo(self) -> str:
        return MODO_PERMITIDO


def verificar_arranque(cfg: Config, entorno: dict[str, str] | None = None) -> None:
    """Se ejecuta al importar la app. Si algo apunta a operación real, el backend NO arranca."""
    entorno = os.environ if entorno is None else entorno
    if cfg.trading_mode != MODO_PERMITIDO:
        raise ModoNoPermitidoError(
            f"TRADING_MODE='{cfg.trading_mode}' no está permitido. Este agente opera EXCLUSIVAMENTE en "
            f"simulación: use TRADING_MODE=paper (o quite la variable). No existe modo real.")
    presentes = [v for v in VARIABLES_PROHIBIDAS if entorno.get(v)]
    if presentes:
        raise ModoNoPermitidoError(
            f"Se encontraron claves de trading en el entorno ({', '.join(presentes)}). El agente no las "
            f"necesita ni las acepta: quítelas del .env. Solo se usan datos públicos de mercado.")
    if cfg.trading_real is not False:
        raise ModoNoPermitidoError("trading_real debe ser False")


config = Config()

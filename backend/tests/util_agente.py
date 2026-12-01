"""Utilidades para probar el ciclo del agente sin salir a internet (MEXC y Ollama simulados)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import numpy as np

from app.config import config
from app.data.http import crear_cliente
from app.engine.agente import ControlAgente
from app.engine.ciclo import AgenteVivo
from app.storage.db import Almacen

DIA = 86_400_000
BASE = 1_700_000_000_000 // DIA * DIA


class ModeloFalso:
    """Pronóstico determinista a partir de las variables (para comparar vivo contra backtest)."""

    def __init__(self, directorio: Path, constante: float | None = None):
        self.directorio, self.constante = directorio, constante
        self.version = "falso-v1"
        self.card = {"umbral_vol_p95": 0.5}

    def predecir(self, x):
        if self.constante is not None:
            return self.constante
        return float(0.6 * x[0] - 0.3 * x[1] + 0.002)

    def predecir_lote(self, X):
        return np.array([self.predecir(x) for x in np.asarray(X)])


class LLMQueConfirma:
    """Gateway falso: siempre confirma la propuesta de las reglas con confianza 0.9."""

    async def disponible(self):
        return True, "ok"

    async def decidir(self, entrada):
        d = {"accion": entrada["propuesta_reglas"]["accion"], "simbolo": entrada["simbolo"],
             "fecha_vela": entrada["fecha_vela"], "confianza": 0.9, "justificacion": "confirmo por prueba"}
        return {"valida": True, "decision": d, "error": None, "tipo_error": None, "prompt_version": "falso",
                "prompt": [{"role": "user", "content": "prueba"}], "respuesta_cruda": json.dumps(d),
                "validacion": {"aprobada": True}, "latencia_ms": 1.0, "modelo_llm": "falso", "entrada": entrada}


def velas_sinteticas(n: int, semilla: int = 5, tendencia: float = 0.0015, ruido: float = 0.02) -> list[list]:
    rng = np.random.default_rng(semilla)
    c = 50_000 * np.cumprod(1 + rng.normal(tendencia, ruido, n))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.01, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.01, n)))
    return [[BASE + i * DIA, f"{o[i]:.2f}", f"{h[i]:.2f}", f"{l[i]:.2f}", f"{c[i]:.2f}", "10", BASE + (i + 1) * DIA - 1,
             "1"] for i in range(n)]


class Mercado:
    """MEXC simulado: entrega las velas cerradas hasta `hasta` (inclusive) más una vela abierta."""

    def __init__(self, klines: list[list], chat=None, tags_ok: bool = True):
        self.klines, self.hasta, self.chat, self.tags_ok = klines, len(klines) - 2, chat, tags_ok
        self.llamadas_chat = 0

    def ahora_ms(self) -> int:
        return BASE + (self.hasta + 1) * DIA + 3_600_000   # 1 h después del cierre de la última vela cerrada

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v3/klines":
            limite = int(req.url.params.get("limit", 500))
            visibles = self.klines[: self.hasta + 2]       # la última es la abierta
            filas = [list(k) for k in visibles[-limite:]]
            filas[-1][6] = 10 ** 15                         # cierre en el futuro → abierta
            return httpx.Response(200, json=filas)
        if req.url.path == "/api/tags":
            if not self.tags_ok:
                raise httpx.ConnectError("Ollama apagado")
            return httpx.Response(200, json={"models": [{"name": config.ollama_modelo}]})
        if req.url.path == "/api/chat":
            self.llamadas_chat += 1
            cuerpo = json.loads(req.content)
            datos = json.loads(cuerpo["messages"][1]["content"].split("\n", 1)[1].rsplit("\n\n", 1)[0])
            return self.chat(datos)
        return httpx.Response(404)


def crear_agente(tmp_path: Path, mercado: Mercado, modelo=None, gateway=None) -> tuple[AgenteVivo, Almacen]:
    from app.ai.gateway import GatewayLLM
    alm = Almacen(tmp_path / "agente.sqlite3")
    ctl = ControlAgente(alm)
    cliente = crear_cliente(config, interno=httpx.MockTransport(mercado.handler))
    gw = gateway or GatewayLLM(cliente, config.ollama_url, config.ollama_modelo, 5.0)
    ag = AgenteVivo(alm, ctl, cliente, modelo if modelo is not None else ModeloFalso(tmp_path, 0.01), gw,
                    reloj_ms=mercado.ahora_ms)
    return ag, alm

"""Ciclo del agente en vivo (Paper): una decisión por vela diaria CERRADA, idempotente.

Cada ciclo:
    1. Descarga velas diarias de MEXC (GET con lista blanca) y descarta la vela abierta.
    2. Calcula las variables con features/indicadores.py (las mismas del backtest).
    3. Por cada vela cerrada nueva (en orden, máx. 10 de rezago):
         Simulador.paso_async → apertura (orden pendiente) → SL/TP → cierre → reglas → LLM → riesgo
    4. Guarda decisión + operaciones + rechazos + estado del simulador en UNA transacción SQLite.
       UNIQUE(simbolo, vela) impide procesar dos veces la misma vela; al reiniciar se recupera el
       estado guardado y se sigue desde la última vela procesada, sin duplicar operaciones.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import httpx
import numpy as np

from ..ai.gateway import GatewayLLM, entrada_llm
from ..broker.paper import PaperBroker
from ..config import RAIZ
from ..data import mexc
from ..errors import AgenteError, AppError, DatosInsuficientesError, ModeloError
from ..features.indicadores import COLUMNAS, a_dataframe, calcular
from ..risk.engine import Costos, ReglasPar
from ..storage.db import Almacen
from ..strategy.rules import ParametrosEstrategia
from .agente import ControlAgente
from .nucleo import Simulador, Vela

log = logging.getLogger("agente.ciclo")
SIMBOLO = "BTCUSDT"
MAX_REZAGO = 10
CAPITAL = 50_000.0
VELAS_A_PEDIR = 80


def cargar_parametros(modelo) -> tuple[ParametrosEstrategia, Costos]:
    """Parámetros elegidos en VA (estrategia.json del modelo). En vivo el LLM es obligatorio."""
    ruta = Path(modelo.directorio) / "estrategia.json" if modelo is not None else None
    if ruta is not None and ruta.is_file():
        e = json.loads(ruta.read_text(encoding="utf-8"))
        p, c = e["parametros"], e["costos"]
        return ParametrosEstrategia(**{**p, "requiere_llm": True}), Costos(**c)
    umbral = float(modelo.card.get("umbral_vol_p95", 0.06438)) if modelo is not None else 0.06438
    return ParametrosEstrategia(umbral_vol=umbral, requiere_llm=True), Costos()


def cargar_reglas_par() -> ReglasPar:
    ruta = RAIZ / "data" / "reglas_par_btcusdt.json"
    return ReglasPar.desde_dict(json.loads(ruta.read_text())) if ruta.is_file() else ReglasPar()


class AgenteVivo:
    def __init__(self, almacen: Almacen, control: ControlAgente, cliente: httpx.AsyncClient, modelo,
                 gateway: GatewayLLM, reloj_ms: Callable[[], int] | None = None):
        self.almacen, self.control, self.cliente, self.modelo, self.gateway = almacen, control, cliente, modelo, gateway
        self.reloj_ms = reloj_ms or (lambda: int(time.time() * 1000))
        self._lock = asyncio.Lock()
        self.params, self.costos = cargar_parametros(modelo)
        self.par = cargar_reglas_par()
        self.ultimo_error: str | None = None
        self.ultimo_ciclo: str | None = None

    # ---- estado ------------------------------------------------------------------------------
    def simulador(self) -> Simulador:
        d = self.almacen.leer_estado("simulador")
        limites = self.control.limites()
        if d:
            return Simulador.desde_dict(d, self.params, limites)
        return Simulador(self.params, limites, PaperBroker(CAPITAL, self.costos, self.par))

    def resumen(self) -> dict:
        sim = self.simulador()
        pos = sim.broker.posicion
        ultimo = self.almacen.leer_estado("ultimo_cierre") or {}
        precio = ultimo.get("close")
        pat = sim.broker.patrimonio(precio) if precio else sim.broker.efectivo
        return {
            "simbolo": SIMBOLO, "capital_inicial": sim.broker.capital_inicial, "efectivo": sim.broker.efectivo,
            "patrimonio": pat, "ultimo_cierre": ultimo, "ultima_vela_procesada": sim.ultima_fecha,
            "posicion": asdict(pos) if pos else None,
            "orden_pendiente": sim.pendiente.a_dict() if sim.pendiente else None,
            "riesgo": {"kill_switch": sim.kill_switch, "patrimonio_maximo": sim.patrimonio_maximo,
                       "drawdown": 1 - pat / sim.patrimonio_maximo if sim.patrimonio_maximo else 0.0,
                       "resultado_dia": pat / sim.patrimonio_dia_anterior - 1 if sim.patrimonio_dia_anterior else 0.0,
                       "limites": self.control.limites().model_dump()},
            "comisiones_total": sim.broker.comisiones_total, "deslizamiento_total": sim.broker.deslizamiento_total,
            "parametros": self.params.a_dict(), "ultimo_ciclo": self.ultimo_ciclo, "ultimo_error": self.ultimo_error,
        }

    # ---- ciclo -------------------------------------------------------------------------------
    async def ejecutar_ciclo(self) -> dict:
        if self._lock.locked():
            raise AgenteError("Ya hay un ciclo en curso")
        async with self._lock:
            try:
                return await self._ciclo()
            except AppError as e:
                self.ultimo_error = f"[{e.codigo}] {e.mensaje}"
                self.almacen.registrar_evento("ciclo_error", e.cuerpo(), "ERROR")
                raise
            finally:
                self.ultimo_ciclo = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    async def _ciclo(self) -> dict:
        datos = await mexc.velas(self.cliente, SIMBOLO, "1d", VELAS_A_PEDIR)
        df = calcular(a_dataframe(datos["velas"]))   # a_dataframe descarta la vela abierta
        sim = self.simulador()
        if sim.ultima_fecha is None:
            nuevas = df.iloc[-1:]                    # primer arranque: solo la última vela cerrada
        else:
            nuevas = df[df["fecha"] > sim.ultima_fecha]
            if len(nuevas) > MAX_REZAGO:
                self.almacen.registrar_evento("rezago", {"velas_pendientes": len(nuevas), "se_procesan": MAX_REZAGO},
                                              "WARNING")
                nuevas = nuevas.iloc[:MAX_REZAGO]
        procesadas, omitidas = [], []
        for _, fila in nuevas.iterrows():
            ms = int(fila["apertura_ms"])
            if self.almacen.vela_procesada(SIMBOLO, ms):
                omitidas.append(fila["fecha"])
                sim = self.simulador()
                continue
            if not bool(fila["valida"]):
                raise DatosInsuficientesError(f"Variables inválidas para {fila['fecha']} (huecos o datos no finitos); "
                                              f"no se procesa y el estado no cambia")
            did = await self._procesar(sim, fila)
            if did is None:          # otra instancia procesó la vela: se recarga el estado guardado
                omitidas.append(fila["fecha"])
                sim = self.simulador()
            else:
                procesadas.append({"id": did, "fecha": fila["fecha"]})
        u = df.iloc[-1]
        self.almacen.guardar_estado("ultimo_cierre", {"fecha": u["fecha"], "close": float(u["close"])})
        self.ultimo_error = None
        return {"procesadas": procesadas, "omitidas_por_idempotencia": omitidas,
                "ultima_vela_cerrada": u["fecha"]}

    async def _procesar(self, sim: Simulador, fila) -> int | None:
        errores: list[dict] = []
        variables = {c: float(fila[c]) for c in COLUMNAS}
        pron = None
        version_modelo = self.modelo.version if self.modelo is not None else None
        if self.modelo is None:
            errores.append({"fuente": "modelo", "error": "modelo no cargado"})
        else:
            try:
                pron = self.modelo.predecir(np.array([variables[c] for c in COLUMNAS]))
            except ModeloError as e:
                errores.append({"fuente": "modelo", "error": e.mensaje})
        cierre_ms = int(fila["apertura_ms"]) + 86_400_000
        antiguedad_h = max(0.0, (self.reloj_ms() - cierre_ms) / 3_600_000)
        llm_ok, motivo_llm = await self.gateway.disponible()
        if not llm_ok:
            errores.append({"fuente": "LLM", "error": motivo_llm})
        llm_info: dict[str, Any] = {}

        async def decisor(ctx, prop, cuenta):
            entrada = entrada_llm(SIMBOLO, ctx, prop, cuenta, sim.limites, version_modelo or "sin-modelo",
                                  sim.params.delta, variables)
            if not llm_ok:
                r = {"valida": False, "error": f"LLM no disponible: {motivo_llm}", "tipo_error": "LLM_CAIDO",
                     "prompt": None, "prompt_version": None, "respuesta_cruda": None, "latencia_ms": 0.0,
                     "validacion": {"aprobada": False, "motivo": motivo_llm}, "entrada": entrada}
            else:
                r = await self.gateway.decidir(entrada)
                if not r["valida"]:
                    errores.append({"fuente": "LLM", "error": r["error"], "tipo": r["tipo_error"]})
            llm_info.update(r)
            return r

        v = Vela.desde(fila)
        reg = await sim.paso_async(v, pron, antiguedad_h, llm_ok, decisor)
        ia = reg["ia"] or {}
        registro = {
            "simbolo": SIMBOLO, "vela_ms": int(fila["apertura_ms"]), "vela_fecha": v.fecha,
            "version_modelo": version_modelo, "prompt_version": ia.get("prompt_version"),
            "entradas": {"vela": reg["vela"], "variables": variables, "pronostico": pron,
                         "antiguedad_h": round(antiguedad_h, 3), "llm_disponible": llm_ok, "cuenta": reg["cuenta"],
                         "parametros": sim.params.a_dict(), "limites": sim.limites.model_dump(),
                         "entrada_llm": ia.get("entrada")},
            "prompt": json.dumps(ia.get("prompt"), ensure_ascii=False) if ia.get("prompt") else None,
            "respuesta_llm": ia.get("respuesta_cruda"),
            "validacion": {**(ia.get("validacion") or {}), "valida": ia.get("valida"), "decision": ia.get("decision"),
                           "tipo_error": ia.get("tipo_error"), "modelo_llm": ia.get("modelo_llm"),
                           "politica": reg["motivo_final"]},
            "propuesta": reg["propuesta"], "riesgo": reg["riesgo"], "accion_final": reg["accion_final"],
            "orden": reg["orden_pendiente"], "eventos": reg["eventos"], "latencia_ms": ia.get("latencia_ms"),
            "errores": errores or None,
            "operaciones": [e for e in reg["eventos"] if e["tipo"] == "ejecucion"],
        }
        did = self.almacen.guardar_decision(registro, {"simulador": sim.a_dict()})
        if did is not None:
            log.info("Vela %s: propuesta %s → final %s (decisión %s)", v.fecha, reg["propuesta"]["accion"],
                     reg["accion_final"], did)
        return did

    def detener_y_liquidar(self) -> dict | None:
        """Al detener: si hay posición, se cierra en Paper al último cierre conocido (DETENCION_MANUAL)."""
        sim = self.simulador()
        ultimo = self.almacen.leer_estado("ultimo_cierre")
        sim.pendiente = None
        ej = None
        if sim.broker.posicion is not None and ultimo:
            ej = sim.broker.liquidar(ultimo["fecha"], float(ultimo["close"]), "DETENCION_MANUAL")
            self.almacen.registrar_evento("liquidacion", ej.a_dict())
        self.almacen.guardar_estado("simulador", sim.a_dict())
        return ej.a_dict() if ej else None

    def restablecer_kill_switch(self) -> None:
        sim = self.simulador()
        pat = sim.broker.patrimonio((self.almacen.leer_estado("ultimo_cierre") or {}).get("close") or 0.0) \
            if sim.broker.posicion else sim.broker.efectivo
        sim.kill_switch, sim.patrimonio_maximo = False, pat
        self.almacen.guardar_estado("simulador", sim.a_dict())
        self.almacen.registrar_evento("kill_switch_restablecido", {"patrimonio": pat}, "WARNING")

    # ---- bucle de fondo --------------------------------------------------------------------------
    async def bucle(self, cada_s: float) -> None:
        while True:
            if self.control.estado == "activo":
                try:
                    await self.ejecutar_ciclo()
                except AppError as e:
                    log.error("Ciclo fallido: %s", e)   # ya quedó en bitácora; se reintenta en el siguiente ciclo
                except Exception as e:  # supervisor: un error inesperado no debe matar el bucle, pero se registra
                    log.exception("Error inesperado en el ciclo")
                    self.ultimo_error = f"{type(e).__name__}: {e}"
                    self.almacen.registrar_evento("ciclo_error_inesperado", {"error": self.ultimo_error}, "CRITICAL")
            await asyncio.sleep(cada_s)

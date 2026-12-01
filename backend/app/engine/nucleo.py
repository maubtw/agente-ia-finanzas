"""Núcleo de simulación compartido por el backtest y el ciclo en vivo (Paper).

Un paso = una vela diaria CERRADA d, procesada siempre en este orden:
    1. Apertura de d: se ejecuta la orden pendiente decidida al cierre de d−1.
    2. Durante d: el PaperBroker revisa SL/TP con high/low (SL primero si se tocan ambos).
    3. Cierre de d: se marca el patrimonio y se actualizan drawdown, pérdida diaria y kill switch.
    4. Reglas (strategy/rules.py) → propuesta.
    5. IA (opcional): confirma o veta (ai/politica.py).
    6. Motor de riesgo → si aprueba, la orden queda pendiente para la apertura de d+1.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Callable

from ..ai.politica import combinar
from ..broker.paper import PaperBroker
from ..risk.engine import Cuenta, MotorRiesgo, Orden
from ..risk.limites import LimitesRiesgo
from ..strategy.rules import Contexto, ParametrosEstrategia, Propuesta, VistaPosicion, evaluar


@dataclass(frozen=True)
class Vela:
    fecha: str
    open: float
    high: float
    low: float
    close: float
    sma20: float
    atr14: float
    vol20: float

    @classmethod
    def desde(cls, d: Any) -> "Vela":
        return cls(str(d["fecha"]), *(float(d[k]) for k in ("open", "high", "low", "close", "sma20", "atr14", "vol20")))


# decisor(contexto, propuesta, cuenta) -> dict con la decisión validada del LLM (ver ai/gateway.py)
Decisor = Callable[[Contexto, Propuesta, Cuenta], dict]


class Simulador:
    def __init__(self, params: ParametrosEstrategia, limites: LimitesRiesgo, broker: PaperBroker):
        self.params, self.limites, self.broker = params, limites, broker
        self.motor = MotorRiesgo(limites, broker.par, broker.costos)
        self.pendiente: Orden | None = None
        self.patrimonio_maximo = broker.capital_inicial
        self.patrimonio_dia_anterior = broker.capital_inicial
        self.kill_switch = False
        self.ultima_fecha: str | None = None

    # ---- pasos ---------------------------------------------------------------------------------
    def abrir_dia(self, v: Vela) -> list[dict]:
        eventos: list[dict] = []
        if self.pendiente is not None:
            ej, cancelada = self.broker.ejecutar_en_apertura(self.pendiente, v.fecha, v.open)
            if ej:
                eventos.append({"tipo": "ejecucion", **ej.a_dict()})
            else:
                eventos.append({"tipo": "orden_cancelada", "motivo": cancelada, "orden": self.pendiente.a_dict()})
            self.pendiente = None
        ej = self.broker.revisar_stops(v.fecha, v.open, v.high, v.low)
        if ej:
            eventos.append({"tipo": "ejecucion", **ej.a_dict()})
        return eventos

    def cerrar_dia(self, v: Vela) -> Cuenta:
        if self.broker.posicion is not None:
            self.broker.posicion.dias_abierta += 1
        pat = self.broker.patrimonio(v.close)
        cuenta = Cuenta(self.broker.efectivo, pat, max(self.patrimonio_maximo, pat), self.patrimonio_dia_anterior,
                        1 if self.broker.posicion else 0, self.kill_switch)
        self.kill_switch = self.motor.actualizar_kill_switch(cuenta)
        return cuenta

    def contexto(self, v: Vela, pronostico: float | None, antiguedad_h: float, llm_disponible: bool) -> Contexto:
        pos = self.broker.posicion
        vista = VistaPosicion(pos.cantidad, pos.precio_entrada, pos.stop_loss, pos.take_profit,
                              pos.dias_abierta) if pos else None
        return Contexto(v.fecha, v.close, v.sma20, v.atr14, v.vol20, pronostico, antiguedad_h, llm_disponible, vista)

    def decidir(self, v: Vela, cuenta: Cuenta, prop: Propuesta, ia: dict | None) -> dict:
        final, motivo_final = combinar(prop.accion, ia, self.limites.confianza_minima_llm)
        riesgo = None
        if final == "COMPRAR":
            r = self.motor.evaluar_entrada(prop, cuenta, v.fecha)
            riesgo = r.a_dict()
            if r.aprobado:
                self.pendiente = r.orden
            else:
                rechazos = [x["nombre"] for x in r.verificaciones if not x["aprobado"]]
                final, motivo_final = "NO_OPERAR", f"rechazada por el motor de riesgo: {', '.join(rechazos)}"
        elif final == "VENDER":
            pos = self.broker.posicion
            r = self.motor.evaluar_salida(prop.motivo, pos.cantidad if pos else 0.0, v.close, v.fecha)
            riesgo = r.a_dict()
            if r.aprobado:
                self.pendiente = r.orden
            else:
                final, motivo_final = "MANTENER", "salida rechazada: no hay posición larga que cerrar"
        # El cierre de d es la referencia de "ayer" para la pérdida diaria de d+1.
        self.patrimonio_dia_anterior = cuenta.patrimonio
        self.patrimonio_maximo = cuenta.patrimonio_maximo
        self.ultima_fecha = v.fecha
        return {"accion_final": final, "motivo_final": motivo_final,
                "riesgo": riesgo or {"aprobado": None, "verificaciones": [], "orden": None},
                "orden_pendiente": self.pendiente.a_dict() if self.pendiente else None}

    def paso(self, v: Vela, pronostico: float | None, antiguedad_h: float = 0.0, llm_disponible: bool = True,
             decisor: Decisor | None = None) -> dict:
        eventos, cuenta, ctx, prop = self._previo(v, pronostico, antiguedad_h, llm_disponible)
        ia = decisor(ctx, prop, cuenta) if decisor is not None else None
        return self._final(v, pronostico, eventos, cuenta, ctx, prop, ia)

    async def paso_async(self, v: Vela, pronostico: float | None, antiguedad_h: float, llm_disponible: bool,
                         decisor_async) -> dict:
        """Idéntico a `paso`, pero con un decisor asíncrono (el LLM en vivo)."""
        eventos, cuenta, ctx, prop = self._previo(v, pronostico, antiguedad_h, llm_disponible)
        ia = await decisor_async(ctx, prop, cuenta) if decisor_async is not None else None
        return self._final(v, pronostico, eventos, cuenta, ctx, prop, ia)

    def _previo(self, v: Vela, pronostico, antiguedad_h, llm_disponible):
        eventos = self.abrir_dia(v)
        cuenta = self.cerrar_dia(v)
        ctx = self.contexto(v, pronostico, antiguedad_h, llm_disponible)
        return eventos, cuenta, ctx, evaluar(ctx, self.params)

    def _final(self, v, pronostico, eventos, cuenta, ctx, prop, ia) -> dict:
        resultado = self.decidir(v, cuenta, prop, ia)
        return {"fecha": v.fecha, "vela": asdict(v), "pronostico": pronostico, "eventos": eventos,
                "cuenta": asdict(cuenta), "contexto": asdict(ctx), "propuesta": prop.a_dict(), "ia": ia,
                **resultado, "patrimonio": cuenta.patrimonio}

    # ---- persistencia ------------------------------------------------------------------------------
    def a_dict(self) -> dict:
        return {"broker": self.broker.a_dict(), "pendiente": self.pendiente.a_dict() if self.pendiente else None,
                "patrimonio_maximo": self.patrimonio_maximo, "patrimonio_dia_anterior": self.patrimonio_dia_anterior,
                "kill_switch": self.kill_switch, "ultima_fecha": self.ultima_fecha,
                "params": self.params.a_dict()}

    @classmethod
    def desde_dict(cls, d: dict, params: ParametrosEstrategia, limites: LimitesRiesgo) -> "Simulador":
        s = cls(params, limites, PaperBroker.desde_dict(d["broker"]))
        s.pendiente = Orden(**d["pendiente"]) if d.get("pendiente") else None
        s.patrimonio_maximo, s.patrimonio_dia_anterior = d["patrimonio_maximo"], d["patrimonio_dia_anterior"]
        s.kill_switch, s.ultima_fecha = d["kill_switch"], d.get("ultima_fecha")
        return s

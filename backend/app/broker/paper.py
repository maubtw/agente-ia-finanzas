"""PaperBroker: el ÚNICO broker del proyecto. Simula ejecuciones; nunca contacta a un exchange.

Supuestos de ejecución (idénticos en backtest y en vivo):
    - La señal se emite al cierre de t y se ejecuta en la APERTURA de t+1.
    - Deslizamiento de 0.05 % contra el operador (compra más cara, vende más barata).
    - Comisión configurable por lado (0.10 % escenario principal; 0 % como sensibilidad).
    - SL/TP se revisan intradía con high/low. Si en una vela se tocan ambos, se asume el SL
      (conservador). Si la apertura salta por debajo del SL (o por encima del TP), se ejecuta en la apertura.
    - Si la apertura de t+1 ya está fuera de [SL, TP], la entrada se CANCELA (el plan quedó inválido).
    - Sin apalancamiento ni cortos: la compra nunca excede el efectivo; la venta cierra la posición exacta.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..risk.engine import Costos, Orden, ReglasPar


@dataclass
class Posicion:
    cantidad: float
    precio_entrada: float
    stop_loss: float
    take_profit: float
    fecha_entrada: str
    comision_entrada: float
    riesgo_planeado: float
    patrimonio_al_decidir: float
    fecha_decision: str
    dias_abierta: int = 0


@dataclass
class Ejecucion:
    lado: str
    fecha: str
    precio: float
    precio_referencia: float
    cantidad: float
    comision: float
    deslizamiento: float
    motivo: str
    stop_loss: float | None = None
    take_profit: float | None = None
    efectivo_despues: float = 0.0
    riesgo_planeado: float | None = None
    patrimonio_al_decidir: float | None = None
    fecha_decision: str | None = None

    def a_dict(self) -> dict:
        return asdict(self)


@dataclass
class PaperBroker:
    capital_inicial: float = 50_000.0
    costos: Costos = field(default_factory=Costos)
    par: ReglasPar = field(default_factory=ReglasPar)
    efectivo: float = -1.0
    posicion: Posicion | None = None
    comisiones_total: float = 0.0
    deslizamiento_total: float = 0.0

    def __post_init__(self):
        if self.efectivo < 0:
            self.efectivo = self.capital_inicial

    # ---- utilidades ----------------------------------------------------------------------------
    def _precio(self, x: float) -> float:
        return round(x, self.par.decimales_precio)

    def patrimonio(self, precio: float) -> float:
        return self.efectivo + (self.posicion.cantidad * precio if self.posicion else 0.0)

    # ---- ejecución -------------------------------------------------------------------------------
    def ejecutar_en_apertura(self, orden: Orden, fecha: str, apertura: float) -> tuple[Ejecucion | None, str | None]:
        """Ejecuta una orden pendiente a la apertura. Devuelve (ejecución, motivo_de_cancelación)."""
        s, c = self.costos.deslizamiento, self.costos.comision
        if orden.lado == "COMPRA":
            if self.posicion is not None:
                return None, "ya hay una posición abierta"
            if not (orden.stop_loss < apertura < orden.take_profit):
                return None, (f"apertura {apertura:,.2f} fuera de [SL {orden.stop_loss:,.2f}, TP "
                              f"{orden.take_profit:,.2f}]: el plan quedó inválido")
            precio = self._precio(apertura * (1 + s))
            q = orden.cantidad
            # Si la apertura quedó por encima del precio de referencia, el riesgo hasta el SL crece:
            # se reduce la cantidad para que el riesgo real nunca supere el aprobado por el motor.
            riesgo_unidad = precio * (1 + c) - orden.stop_loss * (1 - s) * (1 - c)
            if orden.riesgo_planeado and riesgo_unidad > 0 and q * riesgo_unidad > orden.riesgo_planeado:
                q = self.par.redondear_cantidad(orden.riesgo_planeado / riesgo_unidad)
            if q * precio * (1 + c) > self.efectivo:  # el gap de apertura no puede crear apalancamiento
                q = self.par.redondear_cantidad(self.efectivo / (precio * (1 + c)))
            if q < self.par.cantidad_minima or q * precio < self.par.nocional_minimo:
                return None, "cantidad por debajo del mínimo del par"
            comision = q * precio * c
            self.efectivo -= q * precio + comision
            self.comisiones_total += comision
            desl = q * (precio - apertura)
            self.deslizamiento_total += desl
            self.posicion = Posicion(q, precio, orden.stop_loss, orden.take_profit, fecha, comision,
                                     orden.riesgo_planeado or 0.0, orden.patrimonio_al_decidir or 0.0,
                                     orden.fecha_decision or "")
            return Ejecucion("COMPRA", fecha, precio, apertura, q, comision, desl, orden.motivo, orden.stop_loss,
                             orden.take_profit, self.efectivo, orden.riesgo_planeado, orden.patrimonio_al_decidir,
                             orden.fecha_decision), None
        if self.posicion is None:
            return None, "no hay posición que vender"
        return self._vender(fecha, apertura, apertura, orden.motivo), None

    def _vender(self, fecha: str, referencia: float, precio_bruto: float, motivo: str) -> Ejecucion:
        pos = self.posicion
        assert pos is not None
        s, c = self.costos.deslizamiento, self.costos.comision
        precio = self._precio(precio_bruto * (1 - s))
        comision = pos.cantidad * precio * c
        self.efectivo += pos.cantidad * precio - comision
        self.comisiones_total += comision
        desl = pos.cantidad * (precio_bruto - precio)
        self.deslizamiento_total += desl
        ej = Ejecucion("VENTA", fecha, precio, referencia, pos.cantidad, comision, desl, motivo, pos.stop_loss,
                       pos.take_profit, self.efectivo)
        self.posicion = None
        return ej

    def revisar_stops(self, fecha: str, apertura: float, maximo: float, minimo: float) -> Ejecucion | None:
        """SL/TP intradía. Conservador: si la vela toca ambos, se asume que el SL ocurrió primero."""
        pos = self.posicion
        if pos is None:
            return None
        if minimo <= pos.stop_loss:
            return self._vender(fecha, pos.stop_loss, min(apertura, pos.stop_loss), "STOP_LOSS")
        if maximo >= pos.take_profit:
            return self._vender(fecha, pos.take_profit, max(apertura, pos.take_profit), "TAKE_PROFIT")
        return None

    def liquidar(self, fecha: str, precio: float, motivo: str) -> Ejecucion | None:
        return self._vender(fecha, precio, precio, motivo) if self.posicion else None

    # ---- persistencia ------------------------------------------------------------------------------
    def a_dict(self) -> dict:
        return {"capital_inicial": self.capital_inicial, "efectivo": self.efectivo,
                "posicion": asdict(self.posicion) if self.posicion else None,
                "comisiones_total": self.comisiones_total, "deslizamiento_total": self.deslizamiento_total,
                "costos": asdict(self.costos), "par": asdict(self.par)}

    @classmethod
    def desde_dict(cls, d: dict) -> "PaperBroker":
        b = cls(d["capital_inicial"], Costos(**d["costos"]), ReglasPar(**d["par"]), d["efectivo"])
        b.posicion = Posicion(**d["posicion"]) if d.get("posicion") else None
        b.comisiones_total, b.deslizamiento_total = d["comisiones_total"], d["deslizamiento_total"]
        return b

"""Motor de riesgo determinista. Se ejecuta ANTES de cada orden y puede rechazarla.

Cada verificación queda registrada como {nombre, aprobado, motivo, valor, limite}. Una orden de
entrada solo se aprueba si TODAS pasan. Las salidas siempre se aprueban (reducen riesgo), pero se
verifica que vendan exactamente la posición abierta (nunca cortos).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from ..strategy.rules import Propuesta
from .limites import LimitesRiesgo


@dataclass(frozen=True)
class Costos:
    comision: float = 0.001        # 0.10 % por lado (escenario principal)
    deslizamiento: float = 0.0005  # 0.05 % contra el precio


@dataclass(frozen=True)
class ReglasPar:
    paso_cantidad: float = 0.000001
    cantidad_minima: float = 0.000001
    decimales_precio: int = 2
    nocional_minimo: float = 1.0

    @classmethod
    def desde_dict(cls, d: dict) -> "ReglasPar":
        return cls(**{k: d[k] for k in ("paso_cantidad", "cantidad_minima", "decimales_precio", "nocional_minimo")})

    def redondear_cantidad(self, q: float) -> float:
        """Redondea HACIA ABAJO al paso del par (nunca aumenta el riesgo)."""
        pasos = math.floor(q / self.paso_cantidad + 1e-9)
        decimales = max(0, -int(math.floor(math.log10(self.paso_cantidad))))
        return round(pasos * self.paso_cantidad, decimales)


@dataclass
class Cuenta:
    efectivo: float
    patrimonio: float
    patrimonio_maximo: float
    patrimonio_dia_anterior: float
    posiciones_abiertas: int
    kill_switch: bool = False


@dataclass(frozen=True)
class Orden:
    lado: str                    # "COMPRA" | "VENTA"
    cantidad: float
    precio_referencia: float
    motivo: str
    stop_loss: float | None = None
    take_profit: float | None = None
    riesgo_planeado: float | None = None     # USDT que se perderían en el SL, con costos
    patrimonio_al_decidir: float | None = None
    fecha_decision: str | None = None

    def a_dict(self) -> dict:
        return asdict(self)


@dataclass
class ResultadoRiesgo:
    aprobado: bool
    verificaciones: list[dict[str, Any]] = field(default_factory=list)
    orden: Orden | None = None

    def a_dict(self) -> dict:
        return {"aprobado": self.aprobado, "verificaciones": self.verificaciones,
                "orden": self.orden.a_dict() if self.orden else None}


def _v(nombre: str, aprobado: bool, motivo: str, valor: Any = None, limite: Any = None) -> dict:
    return {"nombre": nombre, "aprobado": bool(aprobado), "motivo": motivo, "valor": valor, "limite": limite}


class MotorRiesgo:
    def __init__(self, limites: LimitesRiesgo, reglas_par: ReglasPar, costos: Costos):
        self.limites, self.par, self.costos = limites, reglas_par, costos

    def riesgo_por_unidad(self, precio: float, sl: float) -> float:
        """Pérdida por unidad si se entra a `precio` y se sale en el SL, incluyendo comisión y deslizamiento."""
        c, s = self.costos.comision, self.costos.deslizamiento
        return precio * (1 + s) * (1 + c) - sl * (1 - s) * (1 - c)

    def actualizar_kill_switch(self, cuenta: Cuenta) -> bool:
        dd = 1 - cuenta.patrimonio / cuenta.patrimonio_maximo if cuenta.patrimonio_maximo > 0 else 0.0
        if dd >= self.limites.drawdown_maximo:
            cuenta.kill_switch = True
        return cuenta.kill_switch

    def evaluar_entrada(self, prop: Propuesta, cuenta: Cuenta, fecha: str | None = None) -> ResultadoRiesgo:
        L, v = self.limites, []
        p, sl, tp = prop.precio_referencia, prop.stop_loss, prop.take_profit

        v.append(_v("solo_largo", prop.accion == "COMPRAR", "solo se abren posiciones largas", prop.accion, "COMPRAR"))
        sl_ok = sl is not None and p is not None and 0 < sl < p
        v.append(_v("stop_loss_obligatorio", sl_ok, "SL definido y por debajo de la entrada" if sl_ok
                    else "orden sin stop loss válido", sl, f"0 < SL < {p}"))
        tp_ok = tp is not None and p is not None and tp > p
        v.append(_v("take_profit_obligatorio", tp_ok, "TP definido y por encima de la entrada" if tp_ok
                    else "orden sin take profit válido", tp, f"> {p}"))
        if not (sl_ok and tp_ok):
            return ResultadoRiesgo(False, v)

        relacion = (tp - p) / (p - sl)
        v.append(_v("relacion_tp_sl", relacion >= L.relacion_tp_sl_minima - 1e-12,
                    f"TP/SL = {relacion:.2f}", round(relacion, 4), L.relacion_tp_sl_minima))
        v.append(_v("max_posiciones", cuenta.posiciones_abiertas < L.max_posiciones,
                    f"{cuenta.posiciones_abiertas} abierta(s)", cuenta.posiciones_abiertas, L.max_posiciones))
        self.actualizar_kill_switch(cuenta)
        dd = 1 - cuenta.patrimonio / cuenta.patrimonio_maximo
        v.append(_v("drawdown_maximo", not cuenta.kill_switch,
                    "kill switch ACTIVO: drawdown alcanzó el límite; no hay nuevas entradas" if cuenta.kill_switch
                    else f"drawdown {dd:.2%}", round(dd, 6), L.drawdown_maximo))
        perdida_dia = cuenta.patrimonio / cuenta.patrimonio_dia_anterior - 1
        v.append(_v("perdida_diaria", perdida_dia > -L.perdida_diaria_maxima,
                    f"resultado del día {perdida_dia:+.2%}", round(perdida_dia, 6), -L.perdida_diaria_maxima))

        riesgo_unidad = self.riesgo_por_unidad(p, sl)
        riesgo_usdt = L.riesgo_por_operacion * cuenta.patrimonio
        q_riesgo = riesgo_usdt / riesgo_unidad if riesgo_unidad > 0 else 0.0
        costo_unidad = p * (1 + self.costos.deslizamiento) * (1 + self.costos.comision)
        q_exposicion = L.exposicion_maxima * cuenta.efectivo / costo_unidad
        q = self.par.redondear_cantidad(min(q_riesgo, q_exposicion))
        v.append(_v("tamano_por_riesgo", q_riesgo > 0,
                    f"{L.riesgo_por_operacion:.2%} del patrimonio ({riesgo_usdt:,.2f} USDT) / riesgo por unidad "
                    f"{riesgo_unidad:,.2f} = {q_riesgo:.6f}", round(q_riesgo, 8), L.riesgo_por_operacion))
        v.append(_v("exposicion_maxima", q * costo_unidad <= L.exposicion_maxima * cuenta.efectivo + 1e-6,
                    "acotado por efectivo disponible (sin apalancamiento)" if q_exposicion < q_riesgo
                    else "dentro del efectivo disponible", round(q * costo_unidad, 2),
                    round(L.exposicion_maxima * cuenta.efectivo, 2)))
        v.append(_v("minimo_del_par", q >= self.par.cantidad_minima and q * p >= self.par.nocional_minimo,
                    f"cantidad {q} (mín {self.par.cantidad_minima}), nocional {q * p:,.2f} USDT "
                    f"(mín {self.par.nocional_minimo})", q, self.par.cantidad_minima))
        v.append(_v("precision_del_par", abs(self.par.redondear_cantidad(q) - q) < 1e-12,
                    f"cantidad redondeada hacia abajo al paso {self.par.paso_cantidad}", q, self.par.paso_cantidad))

        aprobado = all(x["aprobado"] for x in v)
        orden = Orden("COMPRA", q, p, "SENAL_ENTRADA", sl, tp, round(q * riesgo_unidad, 6), cuenta.patrimonio,
                      fecha) if aprobado else None
        return ResultadoRiesgo(aprobado, v, orden)

    def evaluar_salida(self, motivo: str, cantidad_posicion: float, precio: float, fecha: str | None = None
                       ) -> ResultadoRiesgo:
        v = [_v("sin_cortos", cantidad_posicion > 0, "la venta cierra exactamente la posición larga abierta",
                cantidad_posicion, "> 0")]
        if cantidad_posicion <= 0:
            return ResultadoRiesgo(False, v)
        return ResultadoRiesgo(True, v, Orden("VENTA", cantidad_posicion, precio, motivo, fecha_decision=fecha))

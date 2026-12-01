"""Reglas de operación. EL MISMO código decide en el backtest y en el ciclo en vivo (Paper).

Se evalúan al CIERRE de la vela t (solo velas cerradas); la orden resultante se ejecuta en la
APERTURA de t+1. Dirección: SOLO LARGO (ver docs/ESTRATEGIA.md).

Entrada (sin posición abierta), todas deben cumplirse:
    1. pronóstico_t > δ
    2. cierre_t > SMA20_t                              (filtro de tendencia)
    3. ninguna invalidación activa
    4. el motor de riesgo aprueba la orden               (risk/engine.py, después de estas reglas)
    SL = cierre_t − k_sl · ATR14_t        TP = cierre_t + k_tp · ATR14_t        (k_tp / k_sl ≥ 1.5)

Invalidación (bloquea entradas; no fuerza salidas):
    - el dato tiene más de 26 h de antigüedad
    - vol20_t por encima del percentil 95 de TR
    - el modelo no está disponible (sin pronóstico)
    - el LLM no está disponible (solo cuando se exige LLM, es decir, en vivo)

Salidas (con posición abierta):
    - STOP_LOSS / TAKE_PROFIT: intradía con high/low (las ejecuta el PaperBroker; si se tocan ambos
      en la misma vela se asume primero el SL)
    - SALIDA_TIEMPO: la posición cumplió N días
    - SALIDA_SENAL: pronóstico_t < 0
    - FIN_DEL_PERIODO: solo en backtest, liquidación al cierre del último día evaluado
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Accion = Literal["COMPRAR", "VENDER", "MANTENER", "NO_OPERAR"]
ACCIONES: tuple[str, ...] = ("COMPRAR", "VENDER", "MANTENER", "NO_OPERAR")
MOTIVOS_SALIDA = ("STOP_LOSS", "TAKE_PROFIT", "SALIDA_TIEMPO", "SALIDA_SENAL", "FIN_DEL_PERIODO",
                  "DETENCION_MANUAL")
DELTAS_CANDIDATOS = (0.0, 0.001, 0.002, 0.003, 0.005)


@dataclass(frozen=True)
class ParametrosEstrategia:
    delta: float = 0.0
    k_sl: float = 2.0
    k_tp: float = 3.0
    dias_max: int = 10
    antiguedad_max_h: float = 26.0
    umbral_vol: float = 0.06438
    requiere_llm: bool = False

    def __post_init__(self):
        if self.k_sl <= 0 or self.k_tp / self.k_sl < 1.5:
            raise ValueError(f"k_tp/k_sl debe ser ≥ 1.5 (k_sl={self.k_sl}, k_tp={self.k_tp})")
        if self.dias_max < 1:
            raise ValueError("dias_max debe ser ≥ 1")

    def a_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VistaPosicion:
    cantidad: float
    precio_entrada: float
    stop_loss: float
    take_profit: float
    dias_abierta: int


@dataclass(frozen=True)
class Contexto:
    """Lo que las reglas ven al cierre de t. Nada posterior a t."""
    fecha: str
    close: float
    sma20: float
    atr14: float
    vol20: float
    pronostico: float | None
    antiguedad_h: float = 0.0
    llm_disponible: bool = True
    posicion: VistaPosicion | None = None


@dataclass
class Propuesta:
    accion: Accion
    motivo: str
    detalle: str
    condiciones: list[dict[str, Any]] = field(default_factory=list)
    precio_referencia: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None

    def a_dict(self) -> dict:
        return asdict(self)


def _cond(nombre: str, cumple: bool, valor: Any, umbral: Any) -> dict:
    return {"nombre": nombre, "cumple": bool(cumple), "valor": valor, "umbral": umbral}


def evaluar(ctx: Contexto, p: ParametrosEstrategia) -> Propuesta:
    """Devuelve la propuesta de las reglas para la vela t. Función pura y determinista."""
    pos = ctx.posicion
    if pos is not None:
        conds = [_cond("dias_abierta < N", pos.dias_abierta < p.dias_max, pos.dias_abierta, p.dias_max),
                 _cond("pronostico >= 0", ctx.pronostico is None or ctx.pronostico >= 0, ctx.pronostico, 0.0)]
        if pos.dias_abierta >= p.dias_max:
            return Propuesta("VENDER", "SALIDA_TIEMPO", f"La posición cumplió {pos.dias_abierta} días (N={p.dias_max})",
                             conds, ctx.close)
        if ctx.pronostico is not None and ctx.pronostico < 0:
            return Propuesta("VENDER", "SALIDA_SENAL", f"Pronóstico {ctx.pronostico:+.4%} < 0", conds, ctx.close)
        return Propuesta("MANTENER", "POSICION_ABIERTA",
                         f"Se mantiene: SL {pos.stop_loss:,.2f} y TP {pos.take_profit:,.2f} siguen vigentes", conds,
                         ctx.close, pos.stop_loss, pos.take_profit)

    invalidaciones = [
        _cond("dato_reciente", ctx.antiguedad_h <= p.antiguedad_max_h, round(ctx.antiguedad_h, 2), p.antiguedad_max_h),
        _cond("volatilidad_normal", ctx.vol20 <= p.umbral_vol, ctx.vol20, p.umbral_vol),
        _cond("modelo_disponible", ctx.pronostico is not None, ctx.pronostico is not None, True),
        _cond("llm_disponible", ctx.llm_disponible or not p.requiere_llm, ctx.llm_disponible, p.requiere_llm),
    ]
    entrada = [
        _cond("pronostico > delta", ctx.pronostico is not None and ctx.pronostico > p.delta, ctx.pronostico, p.delta),
        _cond("cierre > SMA20", ctx.close > ctx.sma20, ctx.close, ctx.sma20),
    ]
    conds = invalidaciones + entrada
    fallida = next((c for c in invalidaciones if not c["cumple"]), None)
    if fallida:
        return Propuesta("NO_OPERAR", f"INVALIDADA_{fallida['nombre'].upper()}",
                         f"Invalidación: {fallida['nombre']} (valor {fallida['valor']}, límite {fallida['umbral']})", conds)
    if all(c["cumple"] for c in entrada):
        sl = ctx.close - p.k_sl * ctx.atr14
        tp = ctx.close + p.k_tp * ctx.atr14
        return Propuesta("COMPRAR", "SENAL_ENTRADA",
                         f"Pronóstico {ctx.pronostico:+.4%} > δ={p.delta:.3%} y cierre sobre SMA20", conds,
                         ctx.close, sl, tp)
    faltan = ", ".join(c["nombre"] for c in entrada if not c["cumple"])
    return Propuesta("NO_OPERAR", "SIN_SENAL", f"No se cumple: {faltan}", conds)

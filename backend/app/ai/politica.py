"""Política de combinación reglas + LLM. Pura y determinista.

El LLM SOLO puede confirmar o vetar la propuesta de las reglas:
    - Propuesta COMPRAR  → se compra solo si el LLM respondió JSON válido, con acción COMPRAR, el
                           símbolo y la vela correctos y confianza ≥ mínima. Si no → NO_OPERAR (veto).
    - Propuesta VENDER   → las salidas definidas son obligatorias (igual que en el backtest); el LLM
                           no puede impedirlas. Su opinión queda registrada.
    - MANTENER/NO_OPERAR → se mantiene la propuesta. El LLM no puede crear una entrada ni una venta
                           que las reglas no propusieron.
Después de esta política, toda orden pasa por el motor de riesgo (que puede rechazarla).
"""
from __future__ import annotations

from typing import Any


def combinar(propuesta_accion: str, ia: dict[str, Any] | None, confianza_minima: float) -> tuple[str, str]:
    """Devuelve (acción_final, motivo). `ia` es None cuando se opera sin LLM (backtest base)."""
    if propuesta_accion == "COMPRAR":
        if ia is None:
            return "COMPRAR", "sin LLM: se sigue la regla"
        if not ia.get("valida"):
            return "NO_OPERAR", f"veto por respuesta inválida del LLM: {ia.get('error', 'sin detalle')}"
        accion, conf = ia["decision"]["accion"], ia["decision"]["confianza"]
        if conf < confianza_minima:
            return "NO_OPERAR", f"veto por confianza baja ({conf:.2f} < {confianza_minima:.2f})"
        if accion != "COMPRAR":
            return "NO_OPERAR", f"veto del LLM (respondió {accion})"
        return "COMPRAR", f"LLM confirma con confianza {conf:.2f}"
    if propuesta_accion == "VENDER":
        return "VENDER", "salida obligatoria por regla; el LLM no puede impedirla"
    if ia is not None and ia.get("valida") and ia["decision"]["accion"] != propuesta_accion:
        return propuesta_accion, (f"el LLM pidió {ia['decision']['accion']} pero solo puede confirmar o vetar; "
                                  f"se mantiene {propuesta_accion}")
    return propuesta_accion, "se sigue la regla"

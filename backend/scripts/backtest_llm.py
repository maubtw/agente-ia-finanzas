"""Compara en TE: estrategia sin LLM, estrategia con LLM (Ollama real) y comprar y mantener.

    cd backend && python -m scripts.backtest_llm

Usa el mismo Simulador (paso_async). Por la política de ai/politica.py, el LLM solo puede cambiar el
resultado cuando las reglas proponen COMPRAR (confirmar o vetar). Por eso solo se le consulta en esas
velas; en las demás su respuesta no podría cambiar la acción final. El prompt y el modelo se fijaron
antes de correr TE.
Salidas: reports/backtest_TE_llm.json y reports/decisiones_llm_TE.csv
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import json
import sys

import pandas as pd

from app.ai.gateway import GatewayLLM, PROMPT_VERSION, entrada_llm
from app.broker.paper import PaperBroker
from app.config import RAIZ, config
from app.data.http import crear_cliente
from app.engine import backtest as bt
from app.engine.nucleo import Simulador, Vela
from app.features.indicadores import COLUMNAS
from app.model.registro import cargar
from app.risk.engine import ReglasPar
from app.risk.limites import LimitesRiesgo
from app.strategy.rules import ParametrosEstrategia
from scripts.backtest import CAPITAL, COSTOS, _guardar, resumen
from scripts.comun import cargar_velas, particion


async def correr() -> int:
    df, info = cargar_velas()
    te = particion(df)["TE"]
    modelo = cargar(config.modelo_dir)
    e = json.loads((config.modelo_dir / "estrategia.json").read_text())
    params = ParametrosEstrategia(**e["parametros"])
    par = ReglasPar.desde_dict(json.loads((RAIZ / "data" / "reglas_par_btcusdt.json").read_text()))
    pred = modelo.predecir_lote(te[COLUMNAS].to_numpy())
    limites = LimitesRiesgo()

    sin_llm = bt.ejecutar(te, pred, params, limites, COSTOS, par, CAPITAL)
    bh = bt.comprar_y_mantener(te, COSTOS, par, CAPITAL)

    sim = Simulador(params, limites, PaperBroker(CAPITAL, COSTOS, par))
    filas_llm, curva, ejecuciones = [], [], []
    async with crear_cliente(config) as cliente:
        gw = GatewayLLM(cliente, config.ollama_url, config.ollama_modelo, config.llm_timeout_s)
        ok, motivo = await gw.disponible()
        if not ok:
            print(f"✘ LLM no disponible: {motivo}", file=sys.stderr)
            return 1
        for (_, fila), p in zip(te.iterrows(), pred):
            variables = {c: float(fila[c]) for c in COLUMNAS}

            async def decisor(ctx, prop, cuenta):
                if prop.accion != "COMPRAR":
                    return None
                r = await gw.decidir(entrada_llm("BTCUSDT", ctx, prop, cuenta, limites, modelo.version,
                                                 params.delta, variables))
                return r

            reg = await sim.paso_async(Vela.desde(fila), float(p), 0.0, True, decisor)
            for ev in reg["eventos"]:
                if ev["tipo"] == "ejecucion":
                    ejecuciones.append(ev)
            curva.append({"fecha": reg["fecha"], "patrimonio": reg["patrimonio"]})
            if reg["ia"] is not None:
                ia = reg["ia"]
                d = ia.get("decision") or {}
                filas_llm.append({"fecha": reg["fecha"], "propuesta": reg["propuesta"]["accion"],
                                  "pronostico": round(float(p), 6), "llm_valida": ia["valida"],
                                  "llm_accion": d.get("accion"), "llm_confianza": d.get("confianza"),
                                  "llm_justificacion": d.get("justificacion"), "error": ia.get("error"),
                                  "accion_final": reg["accion_final"], "politica": reg["motivo_final"],
                                  "latencia_ms": ia["latencia_ms"]})
                print(f"  {reg['fecha']}: reglas COMPRAR → LLM {d.get('accion') or ia.get('tipo_error')} "
                      f"({d.get('confianza')}) → {reg['accion_final']}  [{ia['latencia_ms']:.0f} ms]")
    ultima = te.iloc[-1]
    sim.pendiente = None
    ej = sim.broker.liquidar(str(ultima["fecha"]), float(ultima["close"]), "FIN_DEL_PERIODO")
    if ej:
        ejecuciones.append(ej.a_dict())
        curva[-1]["patrimonio"] = sim.broker.efectivo
    ops = bt.emparejar(ejecuciones)
    eq = pd.Series([c["patrimonio"] for c in curva], index=pd.to_datetime([c["fecha"] for c in curva]))
    con_llm = bt.metricas(eq, ops, CAPITAL, sim.broker)
    confirmadas = sum(1 for f in filas_llm if f["accion_final"] == "COMPRAR")
    vetos = sum(1 for f in filas_llm if f["accion_final"] != "COMPRAR")
    invalidas = sum(1 for f in filas_llm if not f["llm_valida"])
    lat = [f["latencia_ms"] for f in filas_llm]
    salida = {
        "generado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "conjunto": "TE",
        "llm": {"proveedor": "Ollama", "modelo": config.ollama_modelo, "prompt_version": PROMPT_VERSION,
                "consultas": len(filas_llm), "confirmaciones": confirmadas, "vetos": vetos,
                "respuestas_invalidas": invalidas,
                "latencia_media_ms": sum(lat) / len(lat) if lat else None, "latencia_max_ms": max(lat) if lat else None},
        "resumen": {"sin_llm": resumen(sin_llm["metricas"]), "con_llm": resumen(con_llm),
                    "comprar_y_mantener": resumen(bh["metricas"])},
        "curvas": {"sin_llm": sin_llm["curva"], "con_llm": curva, "comprar_y_mantener": bh["curva"]},
        "operaciones_con_llm": ops, "decisiones_llm": filas_llm,
    }
    _guardar(config.reportes_dir / "backtest_TE_llm.json", salida)
    with (config.reportes_dir / "decisiones_llm_TE.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas_llm[0].keys()))
        w.writeheader()
        w.writerows(filas_llm)
    print("✔ Comparación en TE:")
    for k, v in salida["resumen"].items():
        print(f"  {k:20s} neto={v['rendimiento_neto']:+.2%}  DD={v['max_drawdown']:.2%}  ops={v['operaciones']}  "
              f"sharpe={v['sharpe']:.2f}")
    print(f"  LLM: {len(filas_llm)} consultas, {confirmadas} confirmaciones, {vetos} vetos, {invalidas} inválidas")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(correr()))

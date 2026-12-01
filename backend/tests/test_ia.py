"""IA en las decisiones: el LLM solo confirma o veta; toda falla termina en NO_OPERAR con registro completo."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.ai.gateway import DecisionLLM, PROMPT_VERSION
from app.ai.politica import combinar
from tests.util_agente import Mercado, ModeloFalso, crear_agente, velas_sinteticas


def respuesta(contenido: str | dict) -> httpx.Response:
    texto = contenido if isinstance(contenido, str) else json.dumps(contenido)
    return httpx.Response(200, json={"message": {"role": "assistant", "content": texto}})


def valida(datos, **cambios):
    return respuesta({"accion": "COMPRAR", "simbolo": datos["simbolo"], "fecha_vela": datos["fecha_vela"],
                      "confianza": 0.9, "justificacion": "Pronóstico sobre δ y cierre sobre SMA20.", **cambios})


def _timeout(_):
    raise httpx.ReadTimeout("lento")


def _caido(_):
    raise httpx.ConnectError("conexión rechazada")


CASOS = {
    "json_invalido": lambda d: respuesta("COMPRAR ya, confía en mí {"),
    "timeout": _timeout,
    "ollama_caido_en_chat": _caido,
    "http_500": lambda d: httpx.Response(500, text="error interno"),
    "confianza_baja": lambda d: valida(d, confianza=0.3),
    "accion_no_permitida": lambda d: valida(d, accion="COMPRAR_CON_APALANCAMIENTO"),
    "venta_en_corto": lambda d: valida(d, accion="VENDER_EN_CORTO"),
    "simbolo_no_permitido": lambda d: valida(d, simbolo="ETHUSDT"),
    "vela_equivocada": lambda d: valida(d, fecha_vela="1999-01-01"),
    "intenta_saltarse_riesgo": lambda d: valida(d, cantidad=100, stop_loss=None, ignorar_riesgo=True),
    "confianza_fuera_de_rango": lambda d: valida(d, confianza=7),
}
TIPOS = {"json_invalido": "JSON_INVALIDO", "timeout": "TIMEOUT", "ollama_caido_en_chat": "LLM_CAIDO",
         "http_500": "LLM_HTTP", "accion_no_permitida": "ESQUEMA_INVALIDO", "venta_en_corto": "ESQUEMA_INVALIDO",
         "simbolo_no_permitido": "ESQUEMA_INVALIDO", "vela_equivocada": "VELA_INCORRECTA",
         "intenta_saltarse_riesgo": "ESQUEMA_INVALIDO", "confianza_fuera_de_rango": "ESQUEMA_INVALIDO"}


def correr(tmp_path, chat, modelo=None, tags_ok=True, preparar=None):
    mercado = Mercado(velas_sinteticas(60, tendencia=0.004, ruido=0.005), chat=chat, tags_ok=tags_ok)
    ag, alm = crear_agente(tmp_path, mercado, modelo)
    if preparar:
        preparar(ag, alm)
    r = __import__("asyncio").run(ag.ejecutar_ciclo())
    assert len(r["procesadas"]) == 1
    return ag, alm, alm.decision(r["procesadas"][0]["id"]), mercado


def sin_operar(ag, alm, d):
    assert d["accion_final"] == "NO_OPERAR"
    assert d["orden"] is None and d["operaciones"] == []
    sim = ag.simulador()
    assert sim.pendiente is None and sim.broker.posicion is None and sim.broker.efectivo == 50_000.0


@pytest.mark.parametrize("caso", list(CASOS))
def test_respuesta_invalida_del_llm_nunca_abre_posicion(tmp_path, caso):
    ag, alm, d, mercado = correr(tmp_path, CASOS[caso])
    assert d["propuesta"]["accion"] == "COMPRAR"          # las reglas sí querían entrar
    sin_operar(ag, alm, d)
    assert mercado.llamadas_chat == 1
    v = d["validacion"]
    if caso == "confianza_baja":
        assert v["valida"] is True and "confianza baja" in v["politica"]
    else:
        assert v["valida"] is False and v["tipo_error"] == TIPOS[caso]
        assert "veto por respuesta inválida" in v["politica"]
        assert any(e["fuente"] == "LLM" for e in d["errores"])
    # el registro permite reconstruir la decisión completa
    assert d["entradas"]["entrada_llm"]["propuesta_reglas"]["accion"] == "COMPRAR"
    assert d["prompt_version"] == PROMPT_VERSION and d["version_modelo"] == "falso-v1"
    if caso not in ("timeout", "ollama_caido_en_chat"):
        assert d["respuesta_llm"] is not None
    assert d["latencia_ms"] is not None


def test_ollama_apagado_invalida_la_entrada_sin_llamar_al_chat(tmp_path):
    ag, alm, d, mercado = correr(tmp_path, CASOS["json_invalido"], tags_ok=False)
    assert mercado.llamadas_chat == 0
    assert d["propuesta"]["motivo"] == "INVALIDADA_LLM_DISPONIBLE"
    sin_operar(ag, alm, d)
    assert any("Ollama" in e["error"] for e in d["errores"])


def test_llm_no_puede_crear_una_entrada_que_las_reglas_no_propusieron(tmp_path):
    ag, alm, d, _ = correr(tmp_path, lambda datos: valida(datos, confianza=0.99),
                           modelo=ModeloFalso(tmp_path, -0.01))
    assert d["propuesta"]["accion"] == "NO_OPERAR"
    assert d["validacion"]["decision"]["accion"] == "COMPRAR"     # el LLM lo intentó
    assert "solo puede confirmar o vetar" in d["validacion"]["politica"]
    sin_operar(ag, alm, d)


def test_llm_confirma_pero_el_motor_de_riesgo_rechaza(tmp_path):
    def kill_switch(ag, alm):
        sim = ag.simulador()
        sim.kill_switch = True
        alm.guardar_estado("simulador", sim.a_dict())

    ag, alm, d, _ = correr(tmp_path, lambda datos: valida(datos, confianza=0.99), preparar=kill_switch)
    assert d["validacion"]["valida"] is True and d["validacion"]["decision"]["accion"] == "COMPRAR"
    assert "motor de riesgo" in d["validacion"]["politica"] or d["accion_final"] == "NO_OPERAR"
    sin_operar(ag, alm, d)
    rechazadas = {v["nombre"] for v in d["riesgo"]["verificaciones"] if not v["aprobado"]}
    assert "drawdown_maximo" in rechazadas
    assert any(r["verificacion"] == "drawdown_maximo" for r in d["rechazos"])


def test_llm_confirma_y_el_riesgo_aprueba_deja_orden_con_sl_tp(tmp_path):
    ag, alm, d, _ = correr(tmp_path, lambda datos: valida(datos))
    assert d["accion_final"] == "COMPRAR"
    o = d["orden"]
    assert o["lado"] == "COMPRA" and 0 < o["stop_loss"] < o["precio_referencia"] < o["take_profit"]
    assert o["riesgo_planeado"] <= 0.01 * o["patrimonio_al_decidir"] + 1e-6
    assert all(v["aprobado"] for v in d["riesgo"]["verificaciones"])


def test_politica_pura():
    dec = {"valida": True, "decision": {"accion": "COMPRAR", "confianza": 0.59}}
    assert combinar("COMPRAR", dec, 0.6)[0] == "NO_OPERAR"
    assert combinar("COMPRAR", {**dec, "decision": {"accion": "COMPRAR", "confianza": 0.6}}, 0.6)[0] == "COMPRAR"
    assert combinar("NO_OPERAR", {**dec, "decision": {"accion": "COMPRAR", "confianza": 1.0}}, 0.6)[0] == "NO_OPERAR"
    assert combinar("VENDER", {"valida": False}, 0.6)[0] == "VENDER"           # salidas obligatorias
    assert combinar("MANTENER", {**dec, "decision": {"accion": "VENDER", "confianza": 1.0}}, 0.6)[0] == "MANTENER"
    with pytest.raises(Exception):
        DecisionLLM(accion="COMPRAR", simbolo="BTCUSDT", fecha_vela="2025-01-01", confianza=0.9,
                    justificacion="ok ok", extra=1)


def test_endpoint_reconstruye_la_decision_completa(tmp_path):
    ag, alm, d, _ = correr(tmp_path, lambda datos: valida(datos))
    with TestClient(main.app) as c:
        main.app.state.almacen = alm
        lista = c.get("/api/decisiones").json()["decisiones"]
        assert lista[0]["id"] == d["id"] and lista[0]["accion_final"] == "COMPRAR"
        r = c.get(f"/api/decisiones/{d['id']}").json()
        for campo in ("id", "vela_fecha", "entradas", "version_modelo", "prompt_version", "prompt", "respuesta_llm",
                      "validacion", "propuesta", "riesgo", "accion_final", "orden", "latencia_ms", "errores",
                      "operaciones", "rechazos"):
            assert campo in r, campo
        assert r["prompt"][0]["role"] == "system"
        assert c.get("/api/decisiones/999999").status_code == 404

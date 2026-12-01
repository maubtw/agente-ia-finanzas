"""Reglas, motor de riesgo, PaperBroker y orden de ejecución del Simulador."""
import pytest

from app.broker.paper import PaperBroker
from app.engine.nucleo import Simulador, Vela
from app.risk.engine import Costos, Cuenta, MotorRiesgo, Orden, ReglasPar
from app.risk.limites import LimitesRiesgo
from app.strategy.rules import Contexto, ParametrosEstrategia, Propuesta, VistaPosicion, evaluar

P = ParametrosEstrategia(delta=0.002, k_sl=2.0, k_tp=3.0, dias_max=10, umbral_vol=0.06)
PAR = ReglasPar()


def ctx(**kw):
    base = dict(fecha="2025-01-01", close=100.0, sma20=95.0, atr14=4.0, vol20=0.03, pronostico=0.01)
    return Contexto(**{**base, **kw})


def cuenta(**kw):
    base = dict(efectivo=50_000.0, patrimonio=50_000.0, patrimonio_maximo=50_000.0,
                patrimonio_dia_anterior=50_000.0, posiciones_abiertas=0)
    return Cuenta(**{**base, **kw})


# ---- reglas --------------------------------------------------------------------------------------

def test_entrada_long_con_sl_y_tp_por_atr():
    p = evaluar(ctx(), P)
    assert p.accion == "COMPRAR" and p.stop_loss == 92.0 and p.take_profit == 112.0
    assert (p.take_profit - 100) / (100 - p.stop_loss) == pytest.approx(1.5)


@pytest.mark.parametrize("cambio, motivo", [
    ({"pronostico": 0.001}, "SIN_SENAL"),
    ({"close": 90.0}, "SIN_SENAL"),
    ({"antiguedad_h": 27.0}, "INVALIDADA_DATO_RECIENTE"),
    ({"vol20": 0.07}, "INVALIDADA_VOLATILIDAD_NORMAL"),
    ({"pronostico": None}, "INVALIDADA_MODELO_DISPONIBLE"),
])
def test_no_entra_sin_senal_o_con_invalidacion(cambio, motivo):
    p = evaluar(ctx(**cambio), P)
    assert p.accion == "NO_OPERAR" and p.motivo == motivo and p.stop_loss is None


def test_llm_caido_invalida_solo_si_se_exige():
    assert evaluar(ctx(llm_disponible=False), P).accion == "COMPRAR"
    p_vivo = ParametrosEstrategia(**{**P.a_dict(), "requiere_llm": True})
    assert evaluar(ctx(llm_disponible=False), p_vivo).motivo == "INVALIDADA_LLM_DISPONIBLE"


def test_salidas_por_tiempo_y_senal():
    pos = VistaPosicion(1.0, 100.0, 92.0, 112.0, dias_abierta=10)
    assert evaluar(ctx(posicion=pos), P).motivo == "SALIDA_TIEMPO"
    pos = VistaPosicion(1.0, 100.0, 92.0, 112.0, dias_abierta=3)
    assert evaluar(ctx(posicion=pos, pronostico=-0.001), P).motivo == "SALIDA_SENAL"
    assert evaluar(ctx(posicion=pos, pronostico=0.0), P).accion == "MANTENER"


def test_parametros_exigen_relacion_minima():
    with pytest.raises(ValueError):
        ParametrosEstrategia(k_sl=2.0, k_tp=2.5)


# ---- motor de riesgo -----------------------------------------------------------------------------

def motor(costos=Costos()):
    return MotorRiesgo(LimitesRiesgo(), PAR, costos)


def prop(sl=92.0, tp=112.0, precio=100.0):
    return Propuesta("COMPRAR", "SENAL_ENTRADA", "", [], precio, sl, tp)


def nombres_rechazados(r):
    return {v["nombre"] for v in r.verificaciones if not v["aprobado"]}


def test_tamano_por_riesgo_de_1pct_con_costos():
    m = motor()
    r = m.evaluar_entrada(prop(), cuenta())
    assert r.aprobado
    riesgo_unidad = m.riesgo_por_unidad(100.0, 92.0)
    assert r.orden.cantidad == pytest.approx(500 / riesgo_unidad, abs=1e-6)
    assert r.orden.riesgo_planeado <= 500.0 + 1e-6
    assert {v["nombre"] for v in r.verificaciones} >= {"stop_loss_obligatorio", "take_profit_obligatorio",
                                                       "tamano_por_riesgo", "exposicion_maxima", "drawdown_maximo",
                                                       "perdida_diaria", "max_posiciones", "minimo_del_par"}


@pytest.mark.parametrize("sl, tp, rechazo", [(None, 112.0, "stop_loss_obligatorio"),
                                             (92.0, None, "take_profit_obligatorio"),
                                             (101.0, 112.0, "stop_loss_obligatorio"),
                                             (92.0, 105.0, "relacion_tp_sl")])
def test_sin_sl_o_tp_validos_se_rechaza(sl, tp, rechazo):
    r = motor().evaluar_entrada(prop(sl, tp), cuenta())
    assert not r.aprobado and r.orden is None and rechazo in nombres_rechazados(r)


def test_exposicion_acotada_al_efectivo_sin_apalancamiento():
    # SL muy cerca → el 1 % de riesgo pediría más que el efectivo; se acota al 100 % del efectivo.
    r = motor(Costos(0, 0)).evaluar_entrada(prop(sl=99.9, tp=100.3), cuenta())
    assert r.aprobado and r.orden.cantidad * 100.0 <= 50_000.0


def test_kill_switch_por_drawdown_y_perdida_diaria():
    r = motor().evaluar_entrada(prop(), cuenta(patrimonio=42_000.0, patrimonio_maximo=50_000.0))
    assert not r.aprobado and "drawdown_maximo" in nombres_rechazados(r)
    r = motor().evaluar_entrada(prop(), cuenta(patrimonio=48_000.0, patrimonio_dia_anterior=50_000.0))
    assert not r.aprobado and "perdida_diaria" in nombres_rechazados(r)
    r = motor().evaluar_entrada(prop(), cuenta(posiciones_abiertas=1))
    assert not r.aprobado and "max_posiciones" in nombres_rechazados(r)


def test_minimo_y_precision_del_par():
    par = ReglasPar(paso_cantidad=0.001, cantidad_minima=0.001, nocional_minimo=5.0)
    assert par.redondear_cantidad(0.0019999) == 0.001
    m = MotorRiesgo(LimitesRiesgo(), par, Costos())
    r = m.evaluar_entrada(prop(), cuenta(efectivo=0.05, patrimonio=0.05, patrimonio_maximo=0.05,
                                         patrimonio_dia_anterior=0.05))
    assert not r.aprobado and "minimo_del_par" in nombres_rechazados(r)


def test_salida_nunca_crea_corto():
    assert not motor().evaluar_salida("SALIDA_SENAL", 0.0, 100.0).aprobado
    r = motor().evaluar_salida("SALIDA_SENAL", 0.5, 100.0)
    assert r.aprobado and r.orden.lado == "VENTA" and r.orden.cantidad == 0.5


# ---- PaperBroker -----------------------------------------------------------------------------------

def orden_compra(q=1.0, sl=92.0, tp=112.0, riesgo=1e9):
    return Orden("COMPRA", q, 100.0, "SENAL_ENTRADA", sl, tp, riesgo, 50_000.0, "2025-01-01")


def test_compra_en_apertura_con_deslizamiento_y_comision():
    b = PaperBroker(50_000.0, Costos(0.001, 0.0005), PAR)
    ej, _ = b.ejecutar_en_apertura(orden_compra(), "2025-01-02", 100.0)
    assert ej.precio == pytest.approx(100.05) and ej.comision == pytest.approx(0.10005)
    assert b.efectivo == pytest.approx(50_000 - 100.05 - 0.10005)


def test_si_se_tocan_sl_y_tp_en_la_misma_vela_gana_el_sl():
    b = PaperBroker(50_000.0, Costos(0, 0), PAR)
    b.ejecutar_en_apertura(orden_compra(), "2025-01-02", 100.0)
    ej = b.revisar_stops("2025-01-03", 100.0, 120.0, 80.0)
    assert ej.motivo == "STOP_LOSS" and ej.precio == 92.0


def test_gap_bajo_el_sl_sale_en_la_apertura():
    b = PaperBroker(50_000.0, Costos(0, 0), PAR)
    b.ejecutar_en_apertura(orden_compra(), "2025-01-02", 100.0)
    ej = b.revisar_stops("2025-01-03", 85.0, 86.0, 84.0)
    assert ej.motivo == "STOP_LOSS" and ej.precio == 85.0


def test_entrada_cancelada_si_la_apertura_ya_rompio_el_plan():
    b = PaperBroker(50_000.0, Costos(0, 0), PAR)
    ej, motivo = b.ejecutar_en_apertura(orden_compra(), "2025-01-02", 91.0)
    assert ej is None and "fuera de" in motivo and b.posicion is None


def test_gap_de_apertura_no_crea_apalancamiento():
    b = PaperBroker(1_000.0, Costos(0.001, 0.0005), PAR)
    ej, _ = b.ejecutar_en_apertura(orden_compra(q=20.0, sl=50.0, tp=200.0), "2025-01-02", 100.0)
    assert b.efectivo >= 0 and ej.cantidad < 10.0


# ---- Simulador: la señal de t se ejecuta en la apertura de t+1 -----------------------------------------

def test_senal_al_cierre_se_ejecuta_en_la_apertura_siguiente():
    sim = Simulador(P, LimitesRiesgo(), PaperBroker(50_000.0, Costos(0, 0), PAR))
    d1 = Vela("2025-01-01", 99.0, 101.0, 98.0, 100.0, 95.0, 4.0, 0.03)
    d2 = Vela("2025-01-02", 103.0, 104.0, 102.0, 103.5, 95.5, 4.0, 0.03)
    r1 = sim.paso(d1, 0.01)
    assert r1["accion_final"] == "COMPRAR" and r1["eventos"] == [] and sim.broker.posicion is None
    assert r1["orden_pendiente"]["stop_loss"] == 92.0 and r1["orden_pendiente"]["take_profit"] == 112.0
    r2 = sim.paso(d2, 0.01)
    compra = r2["eventos"][0]
    assert compra["lado"] == "COMPRA" and compra["fecha"] == "2025-01-02" and compra["precio"] == 103.0
    assert r2["accion_final"] == "MANTENER"


def test_estado_del_simulador_se_restaura_igual():
    sim = Simulador(P, LimitesRiesgo(), PaperBroker(50_000.0, Costos(), PAR))
    sim.paso(Vela("2025-01-01", 99.0, 101.0, 98.0, 100.0, 95.0, 4.0, 0.03), 0.01)
    copia = Simulador.desde_dict(sim.a_dict(), P, LimitesRiesgo())
    assert copia.a_dict() == sim.a_dict()


def test_apertura_mas_alta_reduce_cantidad_para_no_exceder_el_riesgo():
    b = PaperBroker(50_000.0, Costos(0.001, 0.0005), PAR)
    orden = Orden("COMPRA", 60.0, 100.0, "SENAL_ENTRADA", 92.0, 112.0, 500.0, 50_000.0, "2025-01-01")
    ej, _ = b.ejecutar_en_apertura(orden, "2025-01-02", 102.0)
    perdida_en_sl = ej.cantidad * (ej.precio * 1.001 - 92.0 * 0.9995 * 0.999)
    assert ej.cantidad < 60.0 and perdida_en_sl <= 500.0 + 1e-6

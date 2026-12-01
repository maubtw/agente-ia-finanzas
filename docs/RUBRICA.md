# Rúbrica → evidencia

Cada fila apunta a un archivo, prueba (`backend/tests/…`), endpoint o captura verificable. Para reproducir:
`cd backend && pytest -q` (122 pruebas, sin internet) y `cd frontend && npm run build`.

> **Regla dura (simulación exclusiva):** no existe camino para enviar órdenes reales ni para operar sin
> controles de riesgo. Evidencia: filas 1.2–1.5 y 2.2. Cualquier `POST/PUT/DELETE` hacia un exchange
> responde 403, el arranque con `TRADING_MODE=live` falla, `broker/` solo contiene `PaperBroker` y toda
> orden pasa por `risk/engine.py`.

## 1. Interfaz, servidor y seguridad (20)

| # | Nivel máximo | Evidencia |
|---|---|---|
| 1.1 | Componentes claramente separados | `backend/app/{data,features,model,strategy,risk,broker,ai,engine,storage,api}/`; diagrama en [SEGURIDAD.md](SEGURIDAD.md); la UI Vue solo llama a `/api/*` (`frontend/src/api.ts`) |
| 1.2 | Rechaza cualquier conexión de operación real | Cliente único con lista blanca `backend/app/data/http.py` → `RealTradingBlockedError` antes de salir a la red. Pruebas `test_seguridad.py::test_cliente_bloquea_ordenes_y_metodos_de_escritura` (7 casos: `POST/GET/DELETE /api/v3/order`, `POST /api/v3/klines`, `openOrders`, `account`, `order/test`) y `test_cliente_bloquea_hosts_no_listados_y_llm_remoto` |
| 1.3 | 403 + bitácora | `POST /api/mexc/order` → `{"codigo":"OPERACION_REAL_BLOQUEADA"}` (`test_api_responde_403_y_registra_en_bitacora`; verificado también contra el servidor real); eventos en `GET /api/agente/bitacora?tipo=operacion_real_bloqueada` |
| 1.4 | No arranca en modo real | `config.py::verificar_arranque`; `test_backend_no_arranca_en_modo_real` levanta un subproceso con `TRADING_MODE=live` y con `MEXC_API_KEY` y comprueba que falla |
| 1.5 | Sin código de órdenes ni claves de trading | Grep automatizado `test_grep_sin_endpoints_de_ordenes_ni_claves_de_trading`; `test_broker_solo_contiene_paper_broker`; `test_dependencias_sin_librerias_de_exchange` |
| 1.6 | Control protegido | iniciar, pausar, detener, ciclo, config y kill-switch → 401 sin clave o con clave incorrecta: `test_rutas_de_control_exigen_api_key` (18 casos); 503 si el servidor no tiene clave |
| 1.7 | Manejo de errores | Errores tipados `backend/app/errors.py`; JSON `{error, codigo, fuente}` (`test_errores_tienen_formato_uniforme`); reintentos 3× con espera creciente y 429 (`test_mexc_limite_de_solicitudes_responde_502`); timeouts en httpx y en el fetch de la UI (20 s); mensajes con fuente y pista en la UI (`mensajeError`); sin `except: pass` |
| 1.8 | Secretos solo en el servidor | `.env.example` sin valores reales; `test_frontend_sin_secretos_ni_llamadas_directas`; la API key del operador se escribe en la UI y vive solo en memoria |
| 1.9 | UI | Banner fijo «MODO SIMULACIÓN — sin órdenes reales»; capturas [agente](captura-agente.png), [decisiones](captura-decisiones.png), [backtest](captura-backtest.png) |

## 2. Estrategia financiera y control de riesgo (25)

| # | Nivel máximo | Evidencia |
|---|---|---|
| 2.1 | SL, TP y tamaño definidos ANTES de cada operación | `strategy/rules.py` (SL/TP por ATR al cierre de t) + `risk/engine.py` (tamaño = 1 % / riesgo por unidad con costos) → orden para la apertura de t+1. `test_cumplimiento.py::verificar_operaciones` comprueba en cada operación que `fecha_decision < fecha_entrada`, que hay SL y TP y que el riesgo es ≤ 1 % |
| 2.2 | Motor de riesgo determinista que puede rechazar | 1 % por operación, 3 % diario, 15 % de drawdown (kill switch), 1 posición, SL/TP obligatorios, relación ≥ 1.5, mínimos y precisión del par. `test_estrategia_riesgo.py` (26 casos) y la tabla `rechazos` (`GET /api/agente/rechazos`) |
| 2.3 | Comisiones y deslizamiento | `broker/paper.py`: 0.10 %/lado (principal) y 0 % (sensibilidad), deslizamiento 0.05 %. [ESTRATEGIA.md §4](ESTRATEGIA.md#4-resultados-en-te): costos pagados en TE 681.93 USDT |
| 2.4 | Justificación de límites | [RIESGO.md](RIESGO.md): por qué 1 %, 3 %, 15 %, k_sl = 2, k_tp = 3, N = 10, fijados antes de ver VA y TE |
| 2.5 | Rentabilidad, pérdida máxima y consistencia | [ESTRATEGIA.md §4–5](ESTRATEGIA.md): neto, CAGR, DD, Sharpe, Sortino, PF, win rate, mensual, 5 pliegues walk-forward + VA + TE; `reports/backtest_TE.json`, `reports/trades_TE.csv`, `reports/equity_TE.png`. Peor operación −497 USDT = 1 R |

## 3. Modelo de ML y predicciones (20)

| # | Nivel máximo | Evidencia |
|---|---|---|
| 3.1 | Validación fuera de muestra | 70/15/15 por fecha del objetivo con asserts (`scripts/comun.py::particion`, `test_particion_temporal_sin_traslape`); TE evaluado una vez (hashes idénticos antes y después); walk-forward de 5 pliegues |
| 3.2 | Sin información futura | `features/indicadores.py` (solo ventanas hacia atrás); `test_variables_no_usan_informacion_futura`; escalador ajustado solo con TR; solo velas cerradas (auditoría en `data/*.meta.json`) |
| 3.3 | Referencia sencilla | Pronóstico cero y regresión lineal ([MODELO.md §4](MODELO.md#4-resultados)) |
| 3.4 | Intento de superarla después de costos | GBR elegido en VA entre 12 candidatos; estrategia con GBR contra lineal, contra reglas sin modelo, contra comprar y mantener y contra efectivo, con costos ([ESTRATEGIA.md §4](ESTRATEGIA.md#4-resultados-en-te)) |
| 3.5 | Explica resultados y limitaciones | [MODELO.md §5–6](MODELO.md#5-interpretación): **no supera al pronóstico cero en TE**, sobreajuste en TR, sesgo de selección en VA y dirección no significativa (p = 0.16) |
| 3.6 | Artefactos versionados | `backend/modelos/btcusdt-1d-v2/model_card.json` (variables, métricas por conjunto, cortes, hashes y caso de prueba); carga con verificación SHA-256; `GET /api/modelo/estado`, `GET /api/pronostico` |

## 4. Integración de IA en decisiones (15)

| # | Nivel máximo | Evidencia |
|---|---|---|
| 4.1 | La IA explica sus decisiones | Justificación del LLM en cada decisión (`validacion.decision.justificacion`), visible en la pestaña Decisiones; ejemplos reales en [IA.md §4](IA.md#4-ejemplos-reales-registrados) |
| 4.2 | Respeta los controles de riesgo | `ai/politica.py` (solo confirma o veta) → después `risk/engine.py`. `test_llm_no_puede_crear_una_entrada_que_las_reglas_no_propusieron`, `test_llm_confirma_pero_el_motor_de_riesgo_rechaza` |
| 4.3 | Registros que reconstruyen cada decisión | SQLite `decisiones` (entradas exactas, versión del modelo, prompt con versión, respuesta cruda, validación, propuesta, cada verificación de riesgo, acción, orden, latencia y errores); `GET /api/decisiones/{id}`; `test_endpoint_reconstruye_la_decision_completa`; idempotencia y reinicio en `test_idempotencia_y_recuperacion_tras_reinicio` |
| 4.4 | Maneja respuestas inválidas e incertidumbre | `test_respuesta_invalida_del_llm_nunca_abre_posicion` (11 casos: JSON inválido, timeout, Ollama caído, HTTP 500, confianza < 0.6, acción y símbolo no permitidos, vela equivocada, intento de saltarse el riesgo, confianza fuera de rango) + `test_ollama_apagado_*`. En todos: NO_OPERAR, sin orden, con registro |
| 4.5 | Comparación sin LLM / con LLM / comprar y mantener | [IA.md §5](IA.md#5-comparación-en-te-sin-llm-con-llm-y-comprar-y-mantener), `reports/backtest_TE_llm.json`: el LLM no mejora (26/26 confirmaciones) |

## 5. Reglas de operación (20)

| # | Nivel máximo | Evidencia |
|---|---|---|
| 5.1 | Entrada, dirección, salidas e invalidación definidas | `strategy/rules.py` (docstring y `evaluar`); [ESTRATEGIA.md §1](ESTRATEGIA.md#1-reglas-un-solo-código-para-backtest-y-simulación) |
| 5.2 | Ejecutadas igual que en el backtest | Mismo `engine/nucleo.py::Simulador` en `engine/backtest.py` y `engine/ciclo.py`; `test_ciclo.py::test_vivo_y_backtest_producen_las_mismas_operaciones` (99 velas una por una: mismas acciones, ejecuciones y patrimonio) |
| 5.3 | Se demuestra que se cumplen en simulación | `test_cumplimiento.py`: cada operación (sintéticas y las 26 reales de `reports/trades_TE.csv`) tuvo SL/TP antes de entrar, riesgo ≤ 1 %, motivo de salida definido, SL o TP tocado dentro del rango de la vela, sin cortos ni posiciones simultáneas |
| 5.4 | Justifica operar solo en largo | [ESTRATEGIA.md §2](ESTRATEGIA.md#2-por-qué-solo-largo): MEXC spot sin margen, el protocolo y la deriva de BTC; evidencia en VA: solo corto −1.13 % contra solo largo +2.03 % (`reports/analisis_cortos_VA.json`) |
| 5.5 | Invalidación | Dato > 26 h, vol20 > p95 de TR, modelo o LLM no disponibles: `test_no_entra_sin_senal_o_con_invalidacion`, `test_llm_caido_invalida_solo_si_se_exige`, `test_rezago_de_varios_dias_se_procesa_en_orden` |

## Estimación honesta

| Criterio | Puntos | Estimación | Por qué no el máximo, si aplica |
|---|---|---|---|
| 1. Interfaz, servidor y seguridad | 20 | 19–20 | UI en Vue y no en React (pendiente de confirmar con el profesor) |
| 2. Estrategia y riesgo | 25 | 21–23 | El análisis es completo, pero la estrategia no le gana al efectivo en TE (−0.59 %) |
| 3. Modelo de ML | 20 | 15–17 | Metodología sólida y honesta, pero el modelo **no supera** a la referencia en TE |
| 4. IA en decisiones | 15 | 13–14 | Controles y registros completos; el LLM no aporta mejora medible |
| 5. Reglas de operación | 20 | 19–20 | — |
| **Total** | **100** | **≈ 87–94** | |

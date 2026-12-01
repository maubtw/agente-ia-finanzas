# Agente IA Finanzas

![versión](https://img.shields.io/badge/versión-1.0.0-4f8cff)
![modo](https://img.shields.io/badge/trading-solo%20simulación%20(Paper)-2fbf71)
![pruebas](https://img.shields.io/badge/pytest-122%20pruebas-2fbf71)
![Vue](https://img.shields.io/badge/Vue-3-42b883?logo=vuedotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-6-3178c6?logo=typescript&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/LLM-Ollama%20local-black)
![licencia](https://img.shields.io/badge/licencia-MIT-lightgrey)

Proyecto académico de **Deep Learning para Finanzas**: un agente que observa velas diarias **cerradas** de
BTCUSDT en MEXC, consulta un modelo de ML, aplica reglas de operación, pide a un LLM local que confirme o
vete, pasa un **motor de riesgo determinista** y simula la ejecución con un **PaperBroker**. Todo queda
registrado en SQLite.

> ⚠️ **MODO SIMULACIÓN — sin órdenes reales.** El backend no arranca con `TRADING_MODE` distinto de `paper`.
> El único cliente HTTP solo permite `GET` de datos públicos, `broker/` solo contiene `PaperBroker`, y
> cualquier intento de orden real responde **403** y queda en la bitácora. Polymarket es **solo informativo**:
> el agente no opera ahí. Nada de esto es recomendación de inversión.

![Pestaña Backtest: métricas en TE, curva de patrimonio contra comprar y mantener y comparación después de costos](docs/captura-backtest.png)

## Resultados reales (resumen honesto)

TE = 2025-07-29 → 2026-11-29 (489 días), evaluado **una sola vez**, con capital de 50,000 USDT, comisión de
0.10 % por lado y deslizamiento de 0.05 %.

| | Resultado en TE |
|---|---|
| **Modelo (GBR) contra pronóstico cero** | RMSE 0.022446 contra **0.022240**; MAE 0.016026 contra **0.015641** → **no supera a la referencia**. Precisión direccional 52.35 % (p = 0.16, no significativa) |
| **Estrategia contra comprar y mantener** | **−0.59 %** (DD −3.28 %, 26 operaciones) contra **−49.32 %** (DD −52.96 %); efectivo 0 % |
| **Con LLM contra sin LLM** | idénticos (el LLM confirmó 26 de 26 entradas): **el LLM no mejora** |

La estrategia pierde muy poco porque su exposición media es ≈18 % (tamaño por 1 % de riesgo), no porque
el modelo prediga bien. Detalle en [MODELO.md](docs/MODELO.md), [ESTRATEGIA.md](docs/ESTRATEGIA.md),
[RIESGO.md](docs/RIESGO.md) e [IA.md](docs/IA.md). La rúbrica con la evidencia de cada punto está en
[RUBRICA.md](docs/RUBRICA.md).

## Arquitectura

```
Navegador (Vue + TS) ──/api──▶ FastAPI
                                 ├─ api/        rutas; control con X-API-Key; errores {error, codigo, fuente}
                                 ├─ engine/     ciclo diario idempotente ─┐  mismo Simulador para
                                 │              backtest ─────────────────┘  backtest y en vivo
                                 ├─ features/   24 variables solo hasta t
                                 ├─ model/      GBR versionado (model card + SHA-256)
                                 ├─ strategy/   reglas: entrada, salida e invalidación (solo largo)
                                 ├─ ai/         gateway Ollama → JSON validado (Pydantic); solo confirma o veta
                                 ├─ risk/       motor determinista (1 %, 3 %, 15 %, 1 posición, SL/TP obligatorios)
                                 ├─ broker/     PaperBroker (único broker)
                                 ├─ storage/    SQLite: decisiones, operaciones, rechazos, bitácora, estado
                                 └─ data/       MEXC y Polymarket ◀── cliente HTTP único con LISTA BLANCA (solo GET)
```

Flujo por vela: **apertura (ejecuta la orden de ayer) → SL/TP intradía → cierre → reglas → LLM → riesgo →
orden pendiente → SQLite**. Diagrama y lista de controles en [SEGURIDAD.md](docs/SEGURIDAD.md).

| Agente | Decisiones (reconstrucción completa) |
|---|---|
| ![Pestaña Agente](docs/captura-agente.png) | ![Pestaña Decisiones](docs/captura-decisiones.png) |

## Instalación

Requisitos: **Python 3.11+**, **Node.js 20.19+ o 22.12+**, **Ollama**.

```bash
git clone https://github.com/maubtw/agente-ia-finanzas.git
cd agente-ia-finanzas
cp .env.example .env            # pon una BACKEND_API_KEY larga; nunca subas .env

# LLM local
brew install ollama             # o https://ollama.com/download
ollama serve &                  # si no corre ya como servicio
ollama pull qwen2.5:3b

# Backend (terminal 1)
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000 --env-file ../.env      # docs: http://localhost:8000/docs

# Frontend (terminal 2)
cd frontend
npm install
npm run dev                     # http://localhost:5173  (si el backend usa otro puerto: VITE_BACKEND_URL=http://localhost:8010 npm run dev)
```

En la pestaña **Agente** escribe la API key del operador (solo se guarda en la memoria de la pestaña) y
usa *Iniciar*, *Pausar*, *Detener* o *Ejecutar ciclo ahora*. Con el agente activo, el bucle revisa cada
`CICLO_SEGUNDOS` si cerró una vela nueva. Una vela ya procesada nunca se vuelve a procesar.

## Reproducir datos, modelo y backtest

```bash
cd backend
python -m scripts.descargar_datos               # velas cerradas paginadas → data/btcusdt_1d_<fecha>.csv + .meta.json
python -m scripts.entrenar_modelo               # TR/VA + walk-forward (TE no se toca)
python -m scripts.backtest                      # elige δ en VA, walk-forward, análisis de cortos
python -m scripts.entrenar_modelo --evaluar-te  # TE, UNA sola vez
python -m scripts.backtest --evaluar-te         # → reports/backtest_TE.json, trades_TE.csv, equity_TE.png
python -m scripts.backtest_llm                  # TE con LLM real → reports/backtest_TE_llm.json
```

## Pruebas

```bash
cd backend && pytest -q          # 122 pruebas, sin salir a internet (httpx.MockTransport)
cd frontend && npm run build     # vue-tsc + build de producción
```

Lo que cubren: lista blanca y 403, arranque rechazado en modo `live`, grep de código de órdenes, 401 en
rutas de control, no fuga de información, partición, reglas, motor de riesgo, broker, **cumplimiento de
reglas operación por operación**, LLM inválido o caído o con confianza baja (nunca opera),
**vivo = backtest**, idempotencia y reinicio.

## Endpoints

| Método | Ruta | Protección | Descripción |
|---|---|---|---|
| GET | `/api/health`, `/api/version` | — | Estado, versión y modo (`paper`) |
| GET | `/api/mexc/ticker`, `/api/mexc/velas`, `/api/mexc/reglas` | — | Datos públicos de MEXC (velas marcadas cerrada/abierta; tamaño mínimo y precisión) |
| GET | `/api/polymarket/mercados` | — | Mercados cripto (solo informativo) |
| POST/PUT/DELETE | `/api/mexc/*`, `/api/polymarket/*` | — | **Siempre 403** `OPERACION_REAL_BLOQUEADA` |
| GET | `/api/modelo/estado`, `/api/pronostico` | — | Modelo cargado y pronóstico del día siguiente |
| GET | `/api/modelo/verificar` | `MODELO_API_KEY` | Repite el caso de prueba y revisa los hashes |
| GET | `/api/agente/estado`, `/api/agente/config` | — | Portafolio Paper, posición, SL/TP, riesgo y límites |
| POST | `/api/agente/{iniciar,pausar,detener,ciclo}` | `X-API-Key` | Control del agente |
| PUT | `/api/agente/config` | `X-API-Key` | Cambia límites dentro de rangos acotados |
| POST | `/api/agente/kill-switch/restablecer` | `X-API-Key` | Restablece el kill switch tras revisión |
| GET | `/api/decisiones`, `/api/decisiones/{id}` | — | Decisiones; reconstrucción completa |
| GET | `/api/agente/operaciones`, `/api/agente/rechazos`, `/api/agente/bitacora` | — | Operaciones Paper, rechazos de riesgo y bitácora |
| GET | `/api/ia/estado` | — | Disponibilidad del LLM local |
| GET | `/api/backtest` | — | Resultados de TE (+ comparación con LLM) |

## Versión

| Campo | Valor |
|---|---|
| Versión | **1.0.0** ([`VERSION`](VERSION), fuente única para UI y API) |
| Fecha | 2026-12-01 |
| Cambios | [`CHANGELOG.md`](CHANGELOG.md) |

## Hoja de ruta

- [x] **v0.1.0**: UI Vue + TS + Vite, backend FastAPI, MEXC y Polymarket en solo lectura
- [x] **v0.2.0**: Modelo versionado con contrato y `/api/pronostico`
- [x] **v1.0.0**: Arquitectura modular solo-Paper, modelo validado fuera de muestra, reglas y motor de
  riesgo, PaperBroker, LLM local que confirma o veta, registros reconstruibles, UI del agente y backtest
- [ ] Siguiente: acumular ciclos diarios reales en Paper y confirmar con el profesor el uso de Vue en lugar de React

## Licencia

[MIT](LICENSE)

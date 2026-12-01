# Seguridad y arquitectura

El agente opera **exclusivamente en simulación (Paper)**. No existe ningún camino de código para
enviar órdenes reales; cada uno de los controles de abajo tiene una prueba automatizada.

## Diagrama de componentes

```mermaid
flowchart LR
    subgraph Navegador
        UI[Vue + TS<br/>banner MODO SIMULACIÓN]
    end
    subgraph Backend FastAPI
        API[api/<br/>rutas + X-API-Key]
        ENG[engine/<br/>ciclo diario]
        STR[strategy/rules.py<br/>reglas]
        RSK[risk/engine.py<br/>motor determinista]
        BRK[broker/paper.py<br/>PaperBroker]
        AI[ai/<br/>gateway LLM]
        MOD[model/ + features/]
        DB[(storage/<br/>SQLite)]
        HTTP[data/http.py<br/>cliente único con lista blanca]
    end
    MEXC[(MEXC API pública)]
    PM[(Polymarket Gamma)]
    OLL[(Ollama local<br/>127.0.0.1)]

    UI -- "/api/* (JSON)" --> API
    API --> ENG
    ENG --> MOD --> STR
    STR -- propuesta --> AI
    AI -- confirma / veta --> RSK
    RSK -- orden aprobada --> BRK
    ENG --> DB
    MOD & API --> HTTP
    AI --> HTTP
    HTTP -- "GET klines, ticker, exchangeInfo" --> MEXC
    HTTP -- "GET /markets" --> PM
    HTTP -- "POST /api/chat (solo loopback)" --> OLL
    HTTP -. "POST / order / otro host ⇒ 403 + bitácora" .-x MEXC
```

Flujo de una decisión: **datos cerrados → variables → modelo → reglas → LLM (confirma o veta) →
motor de riesgo → PaperBroker → SQLite**. El LLM nunca ve claves y nunca llega al broker sin
pasar por el motor de riesgo.

## Controles

| # | Control | Dónde | Prueba |
|---|---------|-------|--------|
| 1 | Cliente HTTP único con lista blanca: solo `GET /api/v3/klines`, `/api/v3/ticker/24hr`, `/api/v3/exchangeInfo` (MEXC) y `GET /markets` (Gamma). Ollama solo `POST /api/chat` en loopback. Todo lo demás lanza `RealTradingBlockedError` **antes** de salir a la red | `backend/app/data/http.py` | `test_seguridad.py::test_cliente_bloquea_*`, `test_cliente_permite_solo_get_de_datos_publicos` |
| 2 | Cualquier `POST/PUT/PATCH/DELETE` a `/api/mexc/*` o `/api/polymarket/*` responde **403** `OPERACION_REAL_BLOQUEADA` y queda en bitácora | `backend/app/api/mercado.py` | `test_api_responde_403_y_registra_en_bitacora` |
| 3 | El backend **no arranca** si `TRADING_MODE` ≠ `paper` o si hay claves de trading en el entorno (`MEXC_API_KEY`, `MEXC_SECRET_KEY`…) | `backend/app/config.py::verificar_arranque` | `test_backend_no_arranca_en_modo_real` (subproceso real) |
| 4 | `broker/` solo contiene `PaperBroker`; no hay dependencias de exchange (ccxt, etc.) | `backend/app/broker/` | `test_broker_solo_contiene_paper_broker`, `test_dependencias_sin_librerias_de_exchange` |
| 5 | Grep automatizado: no hay rutas de órdenes, firmas HMAC ni claves de trading en `backend/app`, `backend/scripts` ni `frontend/src` | — | `test_grep_sin_endpoints_de_ordenes_ni_claves_de_trading` |
| 6 | Rutas de control (iniciar, pausar, detener, ciclo, config) exigen `X-API-Key` comparada en tiempo constante; sin clave configurada quedan cerradas (503) | `backend/app/api/deps.py` | `test_rutas_de_control_exigen_api_key`, `test_sin_clave_configurada_*` |
| 7 | Límites de riesgo acotados: ningún cambio puede apagar un control, habilitar apalancamiento ni abrir más de una posición | `backend/app/risk/limites.py` | `test_config_no_permite_apagar_controles_ni_apalancamiento` |
| 8 | Secretos solo en `.env` del servidor; el frontend no tiene claves, no usa `VITE_*` para secretos y no llama a MEXC/Polymarket directamente | `frontend/src/api.ts`, `.env.example` | `test_frontend_sin_secretos_ni_llamadas_directas` |
| 9 | El LLM solo recibe datos numéricos estructurados (nunca texto de Polymarket ni claves) y su salida se valida con Pydantic; solo puede confirmar o vetar | `backend/app/ai/` | `test_ia.py` |
| 10 | Errores uniformes `{error, codigo, fuente}`, reintentos limitados con espera creciente, timeouts, sin `except: pass` | `backend/app/errors.py`, `backend/app/main.py` | `test_errores_tienen_formato_uniforme`, `test_mexc_limite_de_solicitudes_responde_502` |
| 11 | Bitácora en SQLite de bloqueos, accesos denegados, cambios de estado y de límites | `backend/app/storage/db.py` | `GET /api/agente/bitacora` |

## Códigos de error

| HTTP | `codigo` | Cuándo |
|------|----------|--------|
| 401 | `NO_AUTORIZADO` | Falta `X-API-Key` o es incorrecta |
| 403 | `OPERACION_REAL_BLOQUEADA` | Cualquier intento de orden real o solicitud fuera de la lista blanca |
| 409 | `AGENTE_CONFLICTO` | Transición inválida (p. ej. pausar un agente detenido) |
| 422 | `ENTRADA_INVALIDA`, `DATOS_INSUFICIENTES` | Parámetro fuera de rango, símbolo no permitido, huecos en velas |
| 502 | `FUENTE_NO_DISPONIBLE` | MEXC/Polymarket caídos o con límite de solicitudes tras 3 intentos |
| 503 | `MODELO_NO_DISPONIBLE`, `LLM_NO_DISPONIBLE`, `CLAVE_NO_CONFIGURADA` | Dependencia no disponible |

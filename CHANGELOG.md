# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [SemVer](https://semver.org/lang/es/).

## [Sin publicar]

## [1.0.0] - 2026-12-01

Agente completo en modo **exclusivamente simulación (Paper)**.

### Fases
- Fase 1 (arquitectura y seguridad): backend separado en data/ features/ model/ strategy/ risk/ broker/ ai/ engine/ storage/ api/; cliente HTTP único con lista blanca (solo GET de datos públicos; lo demás → 403 `OPERACION_REAL_BLOQUEADA` + bitácora); arranque rechazado si `TRADING_MODE`≠paper o hay claves de trading; rutas de control con X-API-Key; errores `{error, codigo, fuente}`; banner de simulación; `docs/SEGURIDAD.md`.
- Fase 2 (datos, modelo y validación): 3,323 velas diarias cerradas de MEXC versionadas en `data/` con auditoría; 24 variables solo hasta t; partición 70/15/15 por fecha del objetivo con asserts; GBR elegido en VA contra pronóstico cero y regresión lineal; walk-forward de 5 pliegues; TE evaluado una vez (el GBR **no** supera al pronóstico cero); model card y `docs/MODELO.md`.
- Fase 3 (estrategia, reglas y riesgo): `strategy/rules.py` (solo largo, SL/TP por ATR, salida por tiempo y por señal, invalidaciones), `risk/engine.py` determinista (1 %, 3 %, 15 %, 1 posición, SL/TP obligatorios, mínimos del par), `PaperBroker` (comisión 0.10 %/0 %, deslizamiento 0.05 %, apertura de t+1, SL primero), mismo `Simulador` para backtest y vivo; δ elegido en VA; TE: estrategia −0.59 % contra comprar y mantener −49.32 %; prueba de cumplimiento por operación; `docs/ESTRATEGIA.md` y `docs/RIESGO.md`.
- Fase 4 (IA en las decisiones): gateway a Ollama local (`qwen2.5:3b`) con salida JSON validada con Pydantic; el LLM solo confirma o veta y toda falla termina en NO_OPERAR; registro completo por vela en SQLite con `GET /api/decisiones/{id}`; ciclo en vivo idempotente con recuperación tras reinicio y la prueba de que produce las mismas operaciones que el backtest; TE con LLM: 26/26 confirmaciones, sin mejora; `docs/IA.md`.
- Fase 5 (UI y entrega): pestañas Agente (estado, iniciar/pausar/detener/ciclo protegidos, posición, SL/TP vigentes, patrimonio, riesgo y límites), Decisiones (detalle reconstruible) y Backtest (métricas, curva contra comprar y mantener, comparación, walk-forward y operaciones); banner fijo de simulación; Polymarket marcado como informativo; `docs/RUBRICA.md`, README y capturas nuevas.

### Resultados (TE, una sola evaluación)
- Modelo GBR: no supera al pronóstico cero (RMSE 0.022446 contra 0.022240).
- Estrategia: −0.59 % contra −49.32 % de comprar y mantener y 0 % del efectivo; con LLM, idéntica.

## [0.2.0] - sin etiqueta (trabajo previo incluido en 1.0.0)

### Añadido
- Modelo de pronóstico versionado en `backend/modelos/<versión>/` con `contrato.json`: orden de las 20 variables, objetivo, versiones de scikit-learn/numpy, SHA-256 de cada archivo y caso de prueba.
- Carga segura: hashes verificados antes de abrir los `.pkl`, versión de scikit-learn comprobada y caso de prueba repetido al arrancar.
- `GET /api/pronostico`: rendimiento estimado del siguiente día con las últimas 21 velas diarias cerradas y consecutivas (sin rellenar huecos), precio implícito y referencia del pronóstico cero.
- `GET /api/modelo/estado` y `GET /api/modelo/verificar` (protegida con `MODELO_API_KEY`, clave exclusiva del modelo).
- `scripts/exportar_modelo.py`: genera un modelo sintético para desarrollo o empaqueta el modelo real de la práctica.
- Pestaña «Pronóstico · modelo» en la UI, con aviso visible cuando el modelo es sintético.
- 12 pruebas nuevas (19 en total).

### Cambiado
- Polymarket solo muestra mercados de la categoría cripto (etiqueta Crypto de Gamma, `tag_id=21`), ordenados por volumen en la propia API. La respuesta incluye `"categoria": "cripto"`.

## [0.1.0] - 2026-11-17

### Añadido
- UI en Vue 3 + TypeScript + Vite con selector de fuente (MEXC / Polymarket), versión visible de UI y API, y panel de tecnologías.
- Panel MEXC: ticker de 24 h, mini gráfica de cierres y tabla de las últimas 10 velas diarias cerradas (BTCUSDT, ETHUSDT).
- Panel Polymarket: mercados abiertos ordenados por volumen con probabilidad implícita por resultado y búsqueda por texto.
- Backend FastAPI con `/api/health`, `/api/version`, `/api/mexc/ticker`, `/api/mexc/velas`, `/api/polymarket/mercados`.
- Reintentos limitados con espera creciente, manejo de límite de solicitudes (429) y errores claros por fuente.
- Ruta de control protegida con API key (`/api/control/estado`).
- Pruebas pytest con transportes HTTP simulados (7 pruebas).
- `VERSION` como fuente única de la versión; `.env.example` sin secretos; `CLAUDE.md` para Claude Code.

### Seguridad
- Sin rutas de órdenes reales; `trading_real` fijo en `false`.
- El frontend no contiene claves ni llama directamente a las APIs externas.

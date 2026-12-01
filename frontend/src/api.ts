// Tipos y cliente del backend. El frontend nunca contiene claves.

export interface Version {
  nombre: string
  version: string
  modo: string
  trading_real: boolean
  tecnologias: Record<string, string[]>
}

export interface Ticker {
  simbolo: string
  ultimo: number
  cambio_pct: number | null
  maximo: number
  minimo: number
  volumen: number
  fuente: string
}

export interface Vela {
  apertura_ms: number
  open: number
  high: number
  low: number
  close: number
  volumen: number
  cierre_ms: number
  cerrada: boolean
}

export interface Velas {
  simbolo: string
  intervalo: string
  velas: Vela[]
  fuente: string
}

export interface Resultado {
  nombre: string
  probabilidad: number
}

export interface Mercado {
  id: string
  pregunta: string
  slug: string
  resultados: Resultado[]
  volumen: number
  liquidez: number
  fecha_fin: string | null
  url: string
}

export interface ModeloEstado {
  cargado: boolean
  motivo?: string | null
  version?: string
  tipo?: string
  sintetico?: boolean
  simbolo?: string
  n_variables?: number
  estimador?: string
  objetivo?: string
  descripcion?: string
}

export interface Pronostico {
  simbolo: string
  modelo: { version: string; tipo: string; estimador?: string; sintetico: boolean }
  fecha_emision: string
  fecha_objetivo: string
  precio_cierre_t: number
  rendimiento_estimado: number
  precio_estimado: number
  direccion: 'sube' | 'baja' | 'sin cambio'
  referencia_cero: { rendimiento: number; precio: number }
  entrada: { n_variables: number; hasta: string; rendimientos: number[] }
  variables: Record<string, number>
  indicadores: { sma20: number; atr14: number }
  trading_real: boolean
  aviso: string
}

/** Error uniforme del backend: {error, codigo, fuente}. */
export class ApiError extends Error {
  codigo: string
  fuente: string
  status: number
  constructor(mensaje: string, codigo = 'ERROR', fuente = 'backend', status = 0) {
    super(mensaje)
    this.codigo = codigo
    this.fuente = fuente
    this.status = status
  }
}

const TIEMPO_MAXIMO_MS = 20_000

async function solicitar<T>(metodo: 'GET' | 'POST' | 'PUT', ruta: string,
                            opciones: { params?: Record<string, string | number>; cuerpo?: unknown; apiKey?: string } = {}): Promise<T> {
  const qs = new URLSearchParams(Object.entries(opciones.params ?? {}).map(([k, v]) => [k, String(v)]))
  const url = qs.size ? `${ruta}?${qs}` : ruta
  const encabezados: Record<string, string> = {}
  // La API key la escribe el operador en la UI y solo vive en memoria; nunca está en el código.
  if (opciones.apiKey) encabezados['X-API-Key'] = opciones.apiKey
  if (opciones.cuerpo !== undefined) encabezados['Content-Type'] = 'application/json'
  const control = new AbortController()
  const temporizador = setTimeout(() => control.abort(), TIEMPO_MAXIMO_MS)
  let r: Response
  try {
    r = await fetch(url, { method: metodo, headers: encabezados, signal: control.signal,
                          body: opciones.cuerpo === undefined ? undefined : JSON.stringify(opciones.cuerpo) })
  } catch (e) {
    const abortado = (e as Error).name === 'AbortError'
    throw new ApiError(abortado ? `El backend no respondió en ${TIEMPO_MAXIMO_MS / 1000} s.`
                                : 'No hay conexión con el backend. ¿Está corriendo en el puerto 8000?', 'SIN_CONEXION')
  } finally {
    clearTimeout(temporizador)
  }
  const cuerpo = await r.json().catch(() => ({}))
  if (!r.ok) {
    throw new ApiError(cuerpo.error ?? cuerpo.detail ?? `Error HTTP ${r.status}`, cuerpo.codigo ?? `HTTP_${r.status}`,
                       cuerpo.fuente ?? 'backend', r.status)
  }
  return cuerpo as T
}

const get = <T>(ruta: string, params: Record<string, string | number> = {}) => solicitar<T>('GET', ruta, { params })

/** Mensaje para mostrar en la UI con la fuente del error. */
export function mensajeError(e: unknown): string {
  if (e instanceof ApiError) {
    const pistas: Record<string, string> = {
      NO_AUTORIZADO: ' Revise la API key del operador.',
      OPERACION_REAL_BLOQUEADA: ' El agente solo opera en simulación.',
      FUENTE_NO_DISPONIBLE: ' Intente de nuevo en unos minutos.',
    }
    return `[${e.fuente}] ${e.message}${pistas[e.codigo] ?? ''}`
  }
  return (e as Error).message ?? String(e)
}

export interface Limites {
  riesgo_por_operacion: number
  exposicion_maxima: number
  perdida_diaria_maxima: number
  drawdown_maximo: number
  max_posiciones: number
  relacion_tp_sl_minima: number
  confianza_minima_llm: number
}

export interface Posicion {
  cantidad: number
  precio_entrada: number
  stop_loss: number
  take_profit: number
  fecha_entrada: string
  dias_abierta: number
  riesgo_planeado: number
}

export interface OrdenPaper {
  lado: 'COMPRA' | 'VENTA'
  cantidad: number
  precio_referencia: number
  motivo: string
  stop_loss: number | null
  take_profit: number | null
  riesgo_planeado: number | null
  patrimonio_al_decidir: number | null
  fecha_decision: string | null
}

export interface EstadoAgente {
  estado: 'detenido' | 'activo' | 'pausado'
  modo: string
  trading_real: boolean
  limites: Limites
  portafolio: {
    simbolo: string
    capital_inicial: number
    efectivo: number
    patrimonio: number
    ultimo_cierre: { fecha?: string; close?: number }
    ultima_vela_procesada: string | null
    posicion: Posicion | null
    orden_pendiente: OrdenPaper | null
    riesgo: { kill_switch: boolean; patrimonio_maximo: number; drawdown: number; resultado_dia: number; limites: Limites }
    comisiones_total: number
    deslizamiento_total: number
    parametros: Record<string, number | boolean>
    ultimo_ciclo: string | null
    ultimo_error: string | null
  }
}

export interface DecisionLLM {
  accion: string
  simbolo: string
  fecha_vela: string
  confianza: number
  justificacion: string
}

export interface ResumenDecision {
  id: number
  vela_fecha: string
  creado: string
  accion_final: string
  propuesta: string
  motivo: string
  llm: DecisionLLM | null
  llm_valido: boolean | null
  politica: string | null
  latencia_ms: number | null
  errores: { fuente: string; error: string }[] | null
  version_modelo: string | null
}

export interface Verificacion {
  nombre: string
  aprobado: boolean
  motivo: string
  valor: unknown
  limite: unknown
}

export interface Condicion {
  nombre: string
  cumple: boolean
  valor: unknown
  umbral: unknown
}

export interface DecisionCompleta {
  id: number
  simbolo: string
  vela_fecha: string
  creado: string
  version_modelo: string | null
  prompt_version: string | null
  entradas: Record<string, unknown> & { pronostico: number | null; antiguedad_h: number; variables: Record<string, number> }
  prompt: { role: string; content: string }[] | null
  respuesta_llm: string | null
  validacion: Record<string, unknown> & { valida?: boolean; politica?: string; tipo_error?: string | null; decision?: DecisionLLM | null }
  propuesta: { accion: string; motivo: string; detalle: string; condiciones: Condicion[]; stop_loss: number | null; take_profit: number | null; precio_referencia: number | null }
  riesgo: { aprobado: boolean | null; verificaciones: Verificacion[] }
  accion_final: string
  orden: OrdenPaper | null
  eventos: Record<string, unknown>[] | null
  latencia_ms: number | null
  errores: { fuente: string; error: string }[] | null
  operaciones: Record<string, unknown>[]
  rechazos: { verificacion: string; motivo: string }[]
}

export interface MetricasBacktest {
  rendimiento_neto: number
  cagr: number
  max_drawdown: number
  sharpe: number
  sortino: number
  profit_factor: number | null
  win_rate: number
  operaciones: number
  comisiones_total: number
  deslizamiento_total: number
  meses_positivos: number
  rendimiento_mensual?: Record<string, number>
  salidas_por_motivo?: Record<string, number>
}

export interface OperacionBacktest {
  fecha_decision: string
  fecha_entrada: string
  precio_entrada: number
  cantidad: number
  stop_loss: number
  take_profit: number
  riesgo_planeado: number
  fecha_salida: string
  precio_salida: number
  motivo_salida: string
  comisiones: number
  pnl: number
  rendimiento: number
  dias: number
}

export interface PuntoCurva { fecha: string; patrimonio: number }

export interface Backtest {
  generado: string
  periodo: { desde: string; hasta: string; dias: number }
  version_modelo: string
  parametros: Record<string, number | boolean>
  capital_inicial: number
  resumen: Record<string, MetricasBacktest>
  metricas: MetricasBacktest
  curvas: Record<string, PuntoCurva[]>
  operaciones: OperacionBacktest[]
  walk_forward: { pliegue: number; desde: string; hasta: string; estrategia: MetricasBacktest; comprar_y_mantener: MetricasBacktest }[]
  comparacion_llm?: { llm: Record<string, unknown>; resumen: Record<string, MetricasBacktest> }
}

export const api = {
  version: () => get<Version>('/api/version'),
  ticker: (simbolo: string) => get<Ticker>('/api/mexc/ticker', { simbolo }),
  velas: (simbolo: string, intervalo = '1d', limite = 30) =>
    get<Velas>('/api/mexc/velas', { simbolo, intervalo, limite }),
  mercados: (limite = 20, busqueda = '') =>
    get<{ mercados: Mercado[]; categoria: string; fuente: string }>('/api/polymarket/mercados', { limite, busqueda }),
  modeloEstado: () => get<ModeloEstado>('/api/modelo/estado'),
  pronostico: (simbolo = 'BTCUSDT') => get<Pronostico>('/api/pronostico', { simbolo }),
  agente: () => get<EstadoAgente>('/api/agente/estado'),
  control: (accion: 'iniciar' | 'pausar' | 'detener' | 'ciclo', apiKey: string) =>
    solicitar<Record<string, unknown>>('POST', `/api/agente/${accion}`, { apiKey }),
  iaEstado: () => get<{ disponible: boolean; motivo: string; modelo: string }>('/api/ia/estado'),
  rechazos: (limite = 20) => get<{ rechazos: { id: number; decision_id: number; ts: string; verificacion: string; motivo: string }[] }>('/api/agente/rechazos', { limite }),
  decisiones: (limite = 50) => get<{ decisiones: ResumenDecision[] }>('/api/decisiones', { limite }),
  decision: (id: number) => get<DecisionCompleta>(`/api/decisiones/${id}`),
  backtest: () => get<Backtest>('/api/backtest'),
}

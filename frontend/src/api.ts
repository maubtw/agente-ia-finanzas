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
  n_rezagos?: number
  objetivo?: string
  descripcion?: string
  metricas_va?: Record<string, number> | null
}

export interface Pronostico {
  simbolo: string
  modelo: { version: string; tipo: string; sintetico: boolean }
  fecha_emision: string
  fecha_objetivo: string
  precio_cierre_t: number
  rendimiento_estimado: number
  precio_estimado: number
  direccion: 'sube' | 'baja' | 'sin cambio'
  referencia_cero: { rendimiento: number; precio: number }
  entrada: { n_rezagos: number; desde: string; hasta: string; rendimientos: number[] }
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

export const api = {
  version: () => get<Version>('/api/version'),
  ticker: (simbolo: string) => get<Ticker>('/api/mexc/ticker', { simbolo }),
  velas: (simbolo: string, intervalo = '1d', limite = 30) =>
    get<Velas>('/api/mexc/velas', { simbolo, intervalo, limite }),
  mercados: (limite = 20, busqueda = '') =>
    get<{ mercados: Mercado[]; categoria: string; fuente: string }>('/api/polymarket/mercados', { limite, busqueda }),
  modeloEstado: () => get<ModeloEstado>('/api/modelo/estado'),
  pronostico: (simbolo = 'BTCUSDT') => get<Pronostico>('/api/pronostico', { simbolo }),
}

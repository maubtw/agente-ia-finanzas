<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, mensajeError, type Backtest, type MetricasBacktest } from '../api'

const b = ref<Backtest | null>(null)
const error = ref('')
const hover = ref<number | null>(null)

const usd = new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const usd2 = new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
const pct = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? '—' : `${x >= 0 ? '+' : ''}${(x * 100).toFixed(d)} %`)
const num = (x: number | null | undefined) => (x === null || x === undefined ? '—' : x.toFixed(2))

const NOMBRES: Record<string, string> = {
  estrategia_ml: 'Estrategia (GBR), principal',
  estrategia_ml_comision_0: 'Estrategia (GBR), comisión 0 %',
  estrategia_lineal: 'Estrategia (regresión lineal)',
  reglas_sin_modelo: 'Reglas sin modelo (ablación)',
  comprar_y_mantener: 'Comprar y mantener',
  comprar_y_mantener_comision_0: 'Comprar y mantener, comisión 0 %',
  efectivo: 'Efectivo',
}

// Serie → color (sigue a la entidad). Efectivo es una referencia: gris punteado.
const SERIES = [
  { clave: 'estrategia_ml', nombre: 'Estrategia (GBR)', clase: 's1' },
  { clave: 'comprar_y_mantener', nombre: 'Comprar y mantener', clase: 's2' },
  { clave: 'efectivo', nombre: 'Efectivo', clase: 'ref' },
]

const W = 820, H = 300, M = { l: 84, r: 210, t: 12, b: 28 }
const grafica = computed(() => {
  if (!b.value) return null
  const curvas = SERIES.map((s) => ({ ...s, puntos: b.value!.curvas[s.clave] ?? [] }))
  const n = curvas[0].puntos.length
  const valores = curvas.flatMap((c) => c.puntos.map((p) => p.patrimonio))
  const min = Math.min(...valores), max = Math.max(...valores)
  const x = (i: number) => M.l + (i / Math.max(n - 1, 1)) * (W - M.l - M.r)
  const y = (v: number) => M.t + (1 - (v - min) / (max - min || 1)) * (H - M.t - M.b)
  const lineas = curvas.map((c) => ({ ...c, d: c.puntos.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.patrimonio).toFixed(1)}`).join(' '),
    finY: y(c.puntos[n - 1].patrimonio), fin: c.puntos[n - 1].patrimonio }))
  // etiquetas directas sin choque: separación mínima de 14 px
  const orden = [...lineas].sort((a, c) => a.finY - c.finY)
  for (let i = 1; i < orden.length; i++) if (orden[i].finY - orden[i - 1].finY < 14) orden[i].finY = orden[i - 1].finY + 14
  const pasos = 4
  const ejeY = Array.from({ length: pasos + 1 }, (_, k) => min + ((max - min) * k) / pasos).map((v) => ({ v, y: y(v) }))
  const fechas = curvas[0].puntos.map((p) => p.fecha)
  const ejeX = [0, Math.floor(n / 3), Math.floor((2 * n) / 3), n - 1].map((i) => ({ i, x: x(i), f: fechas[i] }))
  return { lineas, ejeY, ejeX, x, y, n, fechas }
})

function mover(ev: MouseEvent) {
  const g = grafica.value
  if (!g) return
  const rect = (ev.currentTarget as SVGSVGElement).getBoundingClientRect()
  const px = ((ev.clientX - rect.left) / rect.width) * W
  const i = Math.round(((px - M.l) / (W - M.l - M.r)) * (g.n - 1))
  hover.value = i >= 0 && i < g.n ? i : null
}

const tarjetas = computed(() => {
  if (!b.value) return []
  const m = b.value.metricas, bh = b.value.resumen.comprar_y_mantener
  return [
    { t: 'Rendimiento neto', v: pct(m.rendimiento_neto), s: `comprar y mantener ${pct(bh.rendimiento_neto)}`, c: m.rendimiento_neto >= 0 ? 'sube' : 'baja' },
    { t: 'Máximo drawdown', v: pct(m.max_drawdown), s: `comprar y mantener ${pct(bh.max_drawdown)}`, c: 'baja' },
    { t: 'Sharpe / Sortino', v: `${num(m.sharpe)} / ${num(m.sortino)}`, s: 'anualizados (365 días)', c: '' },
    { t: 'Profit factor · win rate', v: `${num(m.profit_factor)} · ${(m.win_rate * 100).toFixed(0)} %`, s: `${m.operaciones} operaciones`, c: '' },
    { t: 'CAGR', v: pct(m.cagr), s: `meses positivos ${(m.meses_positivos * 100).toFixed(0)} %`, c: '' },
    { t: 'Costos pagados', v: usd2.format(m.comisiones_total + m.deslizamiento_total), s: `comisión ${usd2.format(m.comisiones_total)} · desliz. ${usd2.format(m.deslizamiento_total)}`, c: '' },
  ]
})

const filasComparacion = computed(() => {
  if (!b.value) return [] as { nombre: string; m: MetricasBacktest }[]
  const filas = Object.entries(b.value.resumen).map(([k, m]) => ({ nombre: NOMBRES[k] ?? k, m }))
  const llm = b.value.comparacion_llm?.resumen?.con_llm
  if (llm) filas.splice(1, 0, { nombre: 'Estrategia (GBR) con LLM', m: llm })
  return filas
})

onMounted(async () => {
  try {
    b.value = await api.backtest()
  } catch (e) {
    error.value = mensajeError(e)
  }
})
</script>

<template>
  <section class="panel">
    <div class="panel-cab">
      <h2>Backtest fuera de muestra (TE)</h2>
      <span v-if="b" class="chip">{{ b.periodo.desde }} → {{ b.periodo.hasta }} · {{ b.periodo.dias }} días · modelo {{ b.version_modelo }}</span>
    </div>
    <p v-if="error" class="aviso">{{ error }}</p>

    <template v-if="b && grafica">
      <p class="nota">Capital 50,000 USDT · comisión 0.10 % por lado · deslizamiento 0.05 % · señal al cierre de t, ejecución en la
        apertura de t+1 · δ = {{ b.parametros.delta }}, SL {{ b.parametros.k_sl }}×ATR, TP {{ b.parametros.k_tp }}×ATR, N = {{ b.parametros.dias_max }}.
        Mismo motor que el agente en vivo. TE se evaluó una sola vez.</p>

      <div class="tarjetas">
        <div v-for="t in tarjetas" :key="t.t" class="tarjeta"><span>{{ t.t }}</span><strong :class="t.c">{{ t.v }}</strong><small>{{ t.s }}</small></div>
      </div>

      <figure class="grafica-bt">
        <div class="leyenda" aria-hidden="true">
          <span v-for="s in SERIES" :key="s.clave"><i :class="s.clase" />{{ s.nombre }}</span>
        </div>
        <svg :viewBox="`0 0 ${W} ${H}`" role="img" aria-label="Patrimonio de la estrategia contra comprar y mantener y efectivo en TE"
             @mousemove="mover" @mouseleave="hover = null">
          <g class="ejes">
            <g v-for="t in grafica.ejeY" :key="t.v">
              <line :x1="M.l" :x2="W - M.r" :y1="t.y" :y2="t.y" />
              <text :x="M.l - 8" :y="t.y + 4" text-anchor="end">{{ usd.format(t.v) }}</text>
            </g>
            <text v-for="t in grafica.ejeX" :key="t.i" :x="t.x" :y="H - 8" text-anchor="middle">{{ t.f }}</text>
          </g>
          <path v-for="l in grafica.lineas" :key="l.clave" :d="l.d" :class="['linea', l.clase]" />
          <g v-for="l in grafica.lineas" :key="`e-${l.clave}`" class="etiqueta">
            <text :x="W - M.r + 8" :y="l.finY + 4">{{ l.nombre }} {{ usd.format(l.fin) }}</text>
          </g>
          <g v-if="hover !== null" class="cursor">
            <line :x1="grafica.x(hover)" :x2="grafica.x(hover)" :y1="M.t" :y2="H - M.b" />
            <circle v-for="l in grafica.lineas" :key="`c-${l.clave}`" :cx="grafica.x(hover)" :cy="grafica.y(l.puntos[hover].patrimonio)" r="4" :class="l.clase" />
          </g>
        </svg>
        <div v-if="hover !== null" class="tooltip">
          <strong>{{ grafica.fechas[hover] }}</strong>
          <span v-for="l in grafica.lineas" :key="`t-${l.clave}`"><i :class="l.clase" />{{ l.nombre }}: {{ usd2.format(l.puntos[hover].patrimonio) }}</span>
        </div>
        <figcaption>Patrimonio diario al cierre. Pase el cursor para ver los valores; la tabla de abajo tiene las cifras exactas.</figcaption>
      </figure>

      <h3>Comparación después de costos</h3>
      <div class="scroll">
        <table class="tabla">
          <thead><tr><th>Escenario</th><th>Rend. neto</th><th>CAGR</th><th>Máx. DD</th><th>Sharpe</th><th>Sortino</th><th>PF</th><th>Win</th><th>Ops</th><th>Costos</th></tr></thead>
          <tbody>
            <tr v-for="f in filasComparacion" :key="f.nombre">
              <td>{{ f.nombre }}</td><td :class="f.m.rendimiento_neto >= 0 ? 'sube' : 'baja'">{{ pct(f.m.rendimiento_neto) }}</td>
              <td>{{ pct(f.m.cagr) }}</td><td>{{ pct(f.m.max_drawdown) }}</td><td>{{ num(f.m.sharpe) }}</td><td>{{ num(f.m.sortino) }}</td>
              <td>{{ f.m.operaciones > 1 ? num(f.m.profit_factor) : '—' }}</td><td>{{ f.m.operaciones ? `${(f.m.win_rate * 100).toFixed(0)} %` : '—' }}</td>
              <td>{{ f.m.operaciones }}</td><td>{{ usd2.format(f.m.comisiones_total + f.m.deslizamiento_total) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="b.comparacion_llm" class="nota">LLM {{ b.comparacion_llm.llm.modelo }}: {{ b.comparacion_llm.llm.consultas }} consultas,
        {{ b.comparacion_llm.llm.confirmaciones }} confirmaciones, {{ b.comparacion_llm.llm.vetos }} vetos. El LLM no cambió el resultado.</p>

      <h3>Consistencia: walk-forward (TR+VA, modelo reentrenado por pliegue)</h3>
      <table class="tabla">
        <thead><tr><th>Pliegue</th><th>Periodo</th><th>Estrategia</th><th>Máx. DD</th><th>Comprar y mantener</th><th>Máx. DD B&amp;H</th></tr></thead>
        <tbody>
          <tr v-for="f in b.walk_forward" :key="f.pliegue">
            <td>{{ f.pliegue }}</td><td>{{ f.desde }} → {{ f.hasta }}</td><td>{{ pct(f.estrategia.rendimiento_neto) }}</td>
            <td>{{ pct(f.estrategia.max_drawdown) }}</td><td>{{ pct(f.comprar_y_mantener.rendimiento_neto) }}</td><td>{{ pct(f.comprar_y_mantener.max_drawdown) }}</td>
          </tr>
        </tbody>
      </table>

      <h3>Operaciones en TE ({{ b.operaciones.length }})</h3>
      <div class="scroll">
        <table class="tabla">
          <thead><tr><th>Decisión</th><th>Entrada</th><th>Precio</th><th>BTC</th><th>SL</th><th>TP</th><th>Riesgo</th><th>Salida</th><th>Precio</th><th>Motivo</th><th>PnL neto</th></tr></thead>
          <tbody>
            <tr v-for="o in b.operaciones" :key="o.fecha_entrada">
              <td>{{ o.fecha_decision }}</td><td>{{ o.fecha_entrada }}</td><td>{{ usd2.format(o.precio_entrada) }}</td><td>{{ o.cantidad.toFixed(6) }}</td>
              <td>{{ usd.format(o.stop_loss) }}</td><td>{{ usd.format(o.take_profit) }}</td><td>{{ usd2.format(o.riesgo_planeado) }}</td>
              <td>{{ o.fecha_salida }}</td><td>{{ usd2.format(o.precio_salida) }}</td><td>{{ o.motivo_salida }}</td>
              <td :class="o.pnl >= 0 ? 'sube' : 'baja'">{{ usd2.format(o.pnl) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.grafica-bt { margin: 0; position: relative; --s1: #257de0; --s2: #f47230; }
@media (prefers-color-scheme: dark) { .grafica-bt { --s1: #338ced; --s2: #e76624; } }
.grafica-bt svg { width: 100%; height: auto; display: block; }
.leyenda { display: flex; gap: 16px; font-size: 0.82rem; color: var(--texto); margin-bottom: 4px; }
.leyenda i, .tooltip i { display: inline-block; width: 14px; height: 3px; margin-right: 6px; vertical-align: middle; border-radius: 2px; }
i.s1 { background: var(--s1); } i.s2 { background: var(--s2); } i.ref { background: var(--tenue); }
.ejes line { stroke: var(--borde); stroke-width: 1; }
.ejes text, .etiqueta text { fill: var(--tenue); font-size: 11px; }
.etiqueta text { fill: var(--texto); }
.linea { fill: none; stroke-width: 2; stroke-linejoin: round; }
.linea.s1 { stroke: var(--s1); } .linea.s2 { stroke: var(--s2); }
.linea.ref { stroke: var(--tenue); stroke-dasharray: 4 4; stroke-width: 1.5; }
.cursor line { stroke: var(--tenue); stroke-width: 1; }
.cursor circle { stroke: var(--superficie); stroke-width: 2; }
.cursor circle.s1 { fill: var(--s1); } .cursor circle.s2 { fill: var(--s2); } .cursor circle.ref { fill: var(--tenue); }
.tooltip { position: absolute; top: 28px; left: 72px; background: var(--superficie); border: 1px solid var(--borde); border-radius: 8px;
  padding: 6px 10px; font-size: 0.8rem; display: grid; gap: 2px; pointer-events: none; box-shadow: 0 2px 8px rgb(0 0 0 / 0.15); }
.grafica-bt figcaption { color: var(--tenue); font-size: 0.8rem; }
h3 { margin: 4px 0 0; font-size: 0.95rem; }
.tarjeta small { color: var(--tenue); font-size: 0.78rem; }
.scroll { overflow-x: auto; }
.scroll td { white-space: nowrap; }
</style>

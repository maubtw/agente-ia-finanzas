<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, mensajeError, type EstadoAgente } from '../api'

const e = ref<EstadoAgente | null>(null)
const ia = ref<{ disponible: boolean; motivo: string; modelo: string } | null>(null)
const rechazos = ref<{ id: number; decision_id: number; ts: string; verificacion: string; motivo: string }[]>([])
const error = ref('')
const aviso = ref('')
const ocupado = ref(false)
// La API key la escribe el operador; vive solo en memoria de esta pestaña (no se guarda ni está en el código).
const apiKey = ref('')

const usd = new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
const pct = (x: number, d = 2) => `${(x * 100).toFixed(d)} %`
const btc = (x: number) => `${x.toFixed(6)} BTC`

const p = computed(() => e.value?.portafolio)
const riesgo = computed(() => p.value?.riesgo)
const usoDrawdown = computed(() => (riesgo.value ? Math.min(1, riesgo.value.drawdown / riesgo.value.limites.drawdown_maximo) : 0))
const usoDia = computed(() =>
  riesgo.value ? Math.min(1, Math.max(0, -riesgo.value.resultado_dia) / riesgo.value.limites.perdida_diaria_maxima) : 0)
const rendimiento = computed(() => (p.value ? p.value.patrimonio / p.value.capital_inicial - 1 : 0))

async function cargar() {
  error.value = ''
  try {
    const [estado, r] = await Promise.all([api.agente(), api.rechazos(10)])
    e.value = estado
    rechazos.value = r.rechazos
  } catch (err) {
    error.value = mensajeError(err)
  }
  try {
    ia.value = await api.iaEstado()
  } catch (err) {
    ia.value = { disponible: false, motivo: mensajeError(err), modelo: '—' }
  }
}

async function accion(a: 'iniciar' | 'pausar' | 'detener' | 'ciclo') {
  if (!apiKey.value) {
    error.value = 'Escriba la API key del operador para usar los controles.'
    return
  }
  ocupado.value = true
  error.value = ''
  aviso.value = ''
  try {
    const r = await api.control(a, apiKey.value)
    aviso.value = a === 'ciclo'
      ? `Ciclo ejecutado: ${(r.procesadas as unknown[]).length} vela(s) nueva(s), última cerrada ${r.ultima_vela_cerrada}.`
      : `Agente ${r.estado}.`
    await cargar()
  } catch (err) {
    error.value = mensajeError(err)
  } finally {
    ocupado.value = false
  }
}

let temporizador: number | undefined
onMounted(() => {
  cargar()
  temporizador = window.setInterval(cargar, 30_000)
})
onUnmounted(() => window.clearInterval(temporizador))
</script>

<template>
  <section class="panel">
    <div class="panel-cab">
      <h2>Agente Paper · BTCUSDT diario</h2>
      <div class="acciones">
        <span v-if="e" class="chip" :class="e.estado === 'activo' ? 'chip-ok' : 'chip-alerta'">estado: {{ e.estado }}</span>
        <span v-if="ia" class="chip" :class="ia.disponible ? 'chip-ok' : 'chip-alerta'" :title="ia.motivo">
          LLM {{ ia.modelo }}: {{ ia.disponible ? 'disponible' : 'no disponible' }}
        </span>
        <button @click="cargar">Actualizar</button>
      </div>
    </div>

    <form class="controles" @submit.prevent>
      <label>API key del operador
        <input v-model="apiKey" type="password" autocomplete="off" placeholder="X-API-Key (solo en memoria)" />
      </label>
      <button type="button" :disabled="ocupado || e?.estado === 'activo'" @click="accion('iniciar')">Iniciar</button>
      <button type="button" :disabled="ocupado || e?.estado !== 'activo'" @click="accion('pausar')">Pausar</button>
      <button type="button" :disabled="ocupado || e?.estado === 'detenido'" @click="accion('detener')">Detener</button>
      <button type="button" :disabled="ocupado" @click="accion('ciclo')">Ejecutar ciclo ahora</button>
    </form>
    <p class="nota">Iniciar, pausar, detener y ejecutar ciclo exigen la API key (401 sin ella). Detener cierra en Paper
      la posición abierta. Una vela ya procesada no se vuelve a procesar.</p>

    <p v-if="error" class="aviso">{{ error }}</p>
    <p v-if="aviso" class="nota exito">{{ aviso }}</p>
    <p v-if="p?.ultimo_error" class="aviso">Último error del ciclo: {{ p.ultimo_error }}</p>

    <template v-if="p && riesgo && e">
      <div class="tarjetas">
        <div class="tarjeta"><span>Patrimonio (último cierre)</span><strong>{{ usd.format(p.patrimonio) }}</strong>
          <small :class="rendimiento >= 0 ? 'sube' : 'baja'">{{ rendimiento >= 0 ? '+' : '' }}{{ pct(rendimiento) }} desde 50,000</small></div>
        <div class="tarjeta"><span>Efectivo</span><strong>{{ usd.format(p.efectivo) }}</strong></div>
        <div class="tarjeta"><span>Última vela procesada</span><strong>{{ p.ultima_vela_procesada ?? '—' }}</strong>
          <small v-if="p.ultimo_cierre.close">cierre {{ usd.format(p.ultimo_cierre.close) }}</small></div>
        <div class="tarjeta"><span>Costos acumulados</span><strong>{{ usd.format(p.comisiones_total + p.deslizamiento_total) }}</strong>
          <small>comisión {{ usd.format(p.comisiones_total) }} · desliz. {{ usd.format(p.deslizamiento_total) }}</small></div>
      </div>

      <h3>Posición</h3>
      <div v-if="p.posicion" class="tarjetas">
        <div class="tarjeta"><span>Cantidad</span><strong>{{ btc(p.posicion.cantidad) }}</strong>
          <small>desde {{ p.posicion.fecha_entrada }} · {{ p.posicion.dias_abierta }} día(s)</small></div>
        <div class="tarjeta"><span>Entrada</span><strong>{{ usd.format(p.posicion.precio_entrada) }}</strong></div>
        <div class="tarjeta"><span>Stop loss vigente</span><strong class="baja">{{ usd.format(p.posicion.stop_loss) }}</strong></div>
        <div class="tarjeta"><span>Take profit vigente</span><strong class="sube">{{ usd.format(p.posicion.take_profit) }}</strong></div>
      </div>
      <p v-else class="nota">Sin posición abierta (solo largo; máximo una posición).</p>
      <p v-if="p.orden_pendiente" class="nota">
        Orden pendiente para la próxima apertura: {{ p.orden_pendiente.lado }} {{ btc(p.orden_pendiente.cantidad) }}
        <template v-if="p.orden_pendiente.stop_loss"> · SL {{ usd.format(p.orden_pendiente.stop_loss) }} · TP {{ usd.format(p.orden_pendiente.take_profit ?? 0) }}</template>
        · {{ p.orden_pendiente.motivo }}
      </p>

      <h3>Estado de riesgo</h3>
      <div class="medidores">
        <div class="medidor">
          <div class="medidor-cab"><span>Drawdown</span><span>{{ pct(riesgo.drawdown) }} de {{ pct(riesgo.limites.drawdown_maximo, 0) }}</span></div>
          <div class="barra-prob"><span :style="{ width: `${usoDrawdown * 100}%` }" /></div>
        </div>
        <div class="medidor">
          <div class="medidor-cab"><span>Resultado del día</span><span>{{ pct(riesgo.resultado_dia) }} (límite −{{ pct(riesgo.limites.perdida_diaria_maxima, 0) }})</span></div>
          <div class="barra-prob"><span :style="{ width: `${usoDia * 100}%` }" /></div>
        </div>
        <div class="medidor">
          <div class="medidor-cab"><span>Kill switch</span>
            <strong :class="riesgo.kill_switch ? 'baja' : 'sube'">{{ riesgo.kill_switch ? '⛔ ACTIVO: sin nuevas entradas' : '✔ inactivo' }}</strong></div>
        </div>
      </div>

      <table class="tabla">
        <caption class="nota">Límites del motor de riesgo (solo lectura; se cambian en el servidor con API key)</caption>
        <tbody>
          <tr><td>Riesgo por operación</td><td>{{ pct(e.limites.riesgo_por_operacion, 1) }} del patrimonio</td></tr>
          <tr><td>Exposición máxima</td><td>{{ pct(e.limites.exposicion_maxima, 0) }} del efectivo (sin apalancamiento)</td></tr>
          <tr><td>Pérdida diaria máxima</td><td>{{ pct(e.limites.perdida_diaria_maxima, 0) }}</td></tr>
          <tr><td>Drawdown máximo (kill switch)</td><td>{{ pct(e.limites.drawdown_maximo, 0) }}</td></tr>
          <tr><td>Posiciones simultáneas</td><td>{{ e.limites.max_posiciones }}</td></tr>
          <tr><td>Relación TP/SL mínima</td><td>{{ e.limites.relacion_tp_sl_minima }}</td></tr>
          <tr><td>Confianza mínima del LLM</td><td>{{ e.limites.confianza_minima_llm }}</td></tr>
          <tr><td>Estrategia</td><td>δ = {{ p.parametros.delta }} · SL {{ p.parametros.k_sl }}×ATR · TP {{ p.parametros.k_tp }}×ATR · N = {{ p.parametros.dias_max }} días</td></tr>
        </tbody>
      </table>

      <template v-if="rechazos.length">
        <h3>Últimos rechazos del motor de riesgo</h3>
        <table class="tabla">
          <thead><tr><th>Fecha</th><th>Decisión</th><th>Verificación</th><th>Motivo</th></tr></thead>
          <tbody>
            <tr v-for="r in rechazos" :key="r.id"><td>{{ r.ts.slice(0, 16) }}</td><td>#{{ r.decision_id }}</td><td>{{ r.verificacion }}</td><td>{{ r.motivo }}</td></tr>
          </tbody>
        </table>
      </template>
      <p class="nota">Último ciclo: {{ p.ultimo_ciclo ?? 'ninguno en esta sesión del servidor' }} · Trading real: desactivado.</p>
    </template>
  </section>
</template>

<style scoped>
.controles { display: flex; flex-wrap: wrap; gap: 8px; align-items: end; }
.controles label { display: grid; gap: 4px; font-size: 0.8rem; color: var(--tenue); }
.controles input { min-width: 260px; }
h3 { margin: 4px 0 0; font-size: 0.95rem; }
.tarjeta small { color: var(--tenue); font-size: 0.78rem; }
.medidores { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
.medidor { border: 1px solid var(--borde); border-radius: 10px; padding: 10px 12px; display: grid; gap: 6px; }
.medidor-cab { display: flex; justify-content: space-between; gap: 8px; font-size: 0.85rem; }
.exito { color: var(--sube); }
.tabla td:last-child { text-align: right; }
</style>

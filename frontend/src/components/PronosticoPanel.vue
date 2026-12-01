<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, mensajeError, type ModeloEstado, type Pronostico } from '../api'

const estado = ref<ModeloEstado | null>(null)
const p = ref<Pronostico | null>(null)
const cargando = ref(false)
const error = ref('')
const actualizado = ref<Date | null>(null)

const usd = new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
const pct = (x: number) => `${x >= 0 ? '+' : ''}${(x * 100).toFixed(3)} %`

// Barras de los rendimientos de entrada, en orden cronológico (r_t-19 … r_t-0)
const barras = computed(() => {
  const r = [...(p.value?.entrada.rendimientos ?? [])].reverse()
  const max = Math.max(...r.map(Math.abs), 1e-9)
  const ancho = 600 / Math.max(r.length, 1)
  return r.map((v, i) => ({ x: i * ancho + 2, w: ancho - 4, y: v >= 0 ? 60 - (v / max) * 55 : 60, h: (Math.abs(v) / max) * 55, sube: v >= 0 }))
})

async function cargar() {
  cargando.value = true
  error.value = ''
  try {
    estado.value = await api.modeloEstado()
    if (estado.value.cargado) {
      p.value = await api.pronostico(estado.value.simbolo ?? 'BTCUSDT')
      actualizado.value = new Date()
    }
  } catch (e) {
    error.value = mensajeError(e)
  } finally {
    cargando.value = false
  }
}

onMounted(cargar)
</script>

<template>
  <section class="panel">
    <div class="panel-cab">
      <h2>Pronóstico del siguiente día</h2>
      <div class="acciones">
        <span v-if="estado?.cargado" class="chip">modelo {{ estado.version }} · {{ estado.estimador }}</span>
        <button :disabled="cargando" @click="cargar">{{ cargando ? 'Calculando…' : 'Actualizar' }}</button>
      </div>
    </div>

    <p v-if="estado?.sintetico" class="aviso">
      Modelo <strong>sintético</strong>: entrenado con datos simulados solo para probar la tubería. Sus pronósticos no
      significan nada sobre BTC.
    </p>
    <p v-if="estado && !estado.cargado" class="aviso">Modelo no disponible: {{ estado.motivo }}</p>
    <p v-if="error" class="aviso">{{ error }}</p>

    <template v-if="p">
      <div class="tarjetas">
        <div class="tarjeta"><span>Cierre del {{ p.fecha_emision }} (t)</span><strong>{{ usd.format(p.precio_cierre_t) }}</strong></div>
        <div class="tarjeta">
          <span>Rendimiento estimado al {{ p.fecha_objetivo }}</span>
          <strong :class="p.direccion === 'sube' ? 'sube' : p.direccion === 'baja' ? 'baja' : ''">{{ pct(p.rendimiento_estimado) }}</strong>
        </div>
        <div class="tarjeta"><span>Precio implícito (t+1)</span><strong>{{ usd.format(p.precio_estimado) }}</strong></div>
        <div class="tarjeta"><span>Referencia: pronóstico cero</span><strong>{{ usd.format(p.referencia_cero.precio) }}</strong></div>
      </div>

      <figure class="grafica">
        <svg viewBox="0 0 600 120" preserveAspectRatio="none" role="img"
             :aria-label="`Los 20 rendimientos diarios rezagados usados como entrada`">
          <line x1="0" x2="600" y1="60" y2="60" stroke="currentColor" stroke-opacity="0.3" vector-effect="non-scaling-stroke" />
          <rect v-for="(b, i) in barras" :key="i" :x="b.x" :y="b.y" :width="b.w" :height="b.h"
                :class="b.sube ? 'barra-sube' : 'barra-baja'" />
        </svg>
        <figcaption>
          20 rendimientos rezagados hasta el {{ p.entrada.hasta }} (de {{ p.entrada.n_variables }} variables: además
          dist. SMA20 {{ (p.variables.dist_sma20 * 100).toFixed(2) }} %, vol20 {{ (p.variables.vol20 * 100).toFixed(2) }} %,
          RSI14 {{ p.variables.rsi14.toFixed(1) }}, ATR14 {{ (p.variables.atr14_pct * 100).toFixed(2) }} %). Solo velas cerradas.
        </figcaption>
      </figure>

      <p class="nota">
        {{ estado?.objetivo }} · En TE este modelo <strong>no superó</strong> al pronóstico cero (ver docs/MODELO.md). {{ p.aviso }} Trading real: desactivado.
        <template v-if="actualizado"> · Calculado {{ actualizado.toLocaleString('es-MX') }}</template>
      </p>
    </template>
  </section>
</template>

<style scoped>
.barra-sube { fill: var(--sube); }
.barra-baja { fill: var(--baja); }
</style>

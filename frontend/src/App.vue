<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { api, mensajeError, type Version } from './api'
import AgentePanel from './components/AgentePanel.vue'
import BacktestPanel from './components/BacktestPanel.vue'
import DecisionesPanel from './components/DecisionesPanel.vue'
import MexcPanel from './components/MexcPanel.vue'
import PolymarketPanel from './components/PolymarketPanel.vue'
import PronosticoPanel from './components/PronosticoPanel.vue'
import TechStack from './components/TechStack.vue'

type Fuente = 'agente' | 'decisiones' | 'backtest' | 'mexc' | 'polymarket' | 'pronostico'

const PESTANAS: { id: Fuente; nombre: string }[] = [
  { id: 'agente', nombre: 'Agente' },
  { id: 'decisiones', nombre: 'Decisiones' },
  { id: 'backtest', nombre: 'Backtest' },
  { id: 'pronostico', nombre: 'Pronóstico' },
  { id: 'mexc', nombre: 'MEXC · datos' },
  { id: 'polymarket', nombre: 'Polymarket · informativo' },
]

const versionUi = __APP_VERSION__
const backend = ref<Version | null>(null)
const backendError = ref('')
const inicial = window.location.hash.slice(1) as Fuente
const fuente = ref<Fuente>(PESTANAS.some((t) => t.id === inicial) ? inicial : 'agente')
watch(fuente, (f) => history.replaceState(null, '', `#${f}`))

onMounted(async () => {
  try {
    backend.value = await api.version()
  } catch (e) {
    backendError.value = mensajeError(e)
  }
})
</script>

<template>
  <div class="banner-simulacion" role="status">MODO SIMULACIÓN — sin órdenes reales</div>
  <header class="barra">
    <div class="marca">
      <span class="logo" aria-hidden="true">◆</span>
      <div>
        <h1>Agente IA Finanzas</h1>
        <p class="sub">Agente de trading BTCUSDT · modelo + reglas + LLM + motor de riesgo · solo simulación (Paper)</p>
      </div>
    </div>
    <div class="versiones">
      <span class="chip">UI v{{ versionUi }}</span>
      <span v-if="backend" class="chip">API v{{ backend.version }}</span>
      <span v-else class="chip chip-alerta" :title="backendError">API sin conexión</span>
      <span class="chip chip-ok">trading real: desactivado</span>
    </div>
  </header>

  <main class="contenido">
    <nav class="selector" role="tablist" aria-label="Secciones">
      <button v-for="t in PESTANAS" :key="t.id" role="tab" :aria-selected="fuente === t.id"
              :class="{ activo: fuente === t.id }" @click="fuente = t.id">{{ t.nombre }}</button>
    </nav>

    <p v-if="backendError" class="aviso">{{ backendError }}</p>

    <AgentePanel v-if="fuente === 'agente'" />
    <DecisionesPanel v-else-if="fuente === 'decisiones'" />
    <BacktestPanel v-else-if="fuente === 'backtest'" />
    <MexcPanel v-else-if="fuente === 'mexc'" />
    <PolymarketPanel v-else-if="fuente === 'polymarket'" />
    <PronosticoPanel v-else />

    <TechStack :tecnologias="backend?.tecnologias" />
  </main>

  <footer class="pie">
    v{{ versionUi }} · Proyecto académico de Deep Learning para Finanzas · Los datos no son recomendación de inversión.
  </footer>
</template>

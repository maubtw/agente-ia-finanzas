<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, mensajeError, type DecisionCompleta, type ResumenDecision } from '../api'

const lista = ref<ResumenDecision[]>([])
const detalle = ref<DecisionCompleta | null>(null)
const error = ref('')
const cargando = ref(false)

const usd = new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })
const pct = (x: number | null | undefined) => (x === null || x === undefined ? '—' : `${(x * 100).toFixed(3)} %`)
const valor = (v: unknown) => (typeof v === 'number' ? (Math.abs(v) < 1 ? v.toFixed(5) : v.toLocaleString('es-MX', { maximumFractionDigits: 2 })) : String(v))
const claseAccion = (a: string) => (a === 'COMPRAR' ? 'sube' : a === 'VENDER' ? 'baja' : '')

async function cargar() {
  cargando.value = true
  error.value = ''
  try {
    lista.value = (await api.decisiones(100)).decisiones
    if (!detalle.value && lista.value.length) await ver(lista.value[0].id)
  } catch (e) {
    error.value = mensajeError(e)
  } finally {
    cargando.value = false
  }
}

async function ver(id: number) {
  try {
    detalle.value = await api.decision(id)
  } catch (e) {
    error.value = mensajeError(e)
  }
}

onMounted(cargar)
</script>

<template>
  <section class="panel">
    <div class="panel-cab">
      <h2>Decisiones registradas</h2>
      <button :disabled="cargando" @click="cargar">{{ cargando ? 'Cargando…' : 'Actualizar' }}</button>
    </div>
    <p v-if="error" class="aviso">{{ error }}</p>
    <p v-else-if="!cargando && !lista.length" class="nota">Aún no hay decisiones. Inicie el agente o ejecute un ciclo en la pestaña Agente.</p>

    <table v-if="lista.length" class="tabla seleccionable">
      <thead><tr><th>#</th><th>Vela</th><th>Reglas</th><th>LLM</th><th>Confianza</th><th>Final</th><th>Latencia</th><th>Errores</th></tr></thead>
      <tbody>
        <tr v-for="d in lista" :key="d.id" :class="{ activa: detalle?.id === d.id }" tabindex="0"
            @click="ver(d.id)" @keydown.enter="ver(d.id)">
          <td>{{ d.id }}</td><td>{{ d.vela_fecha }}</td><td>{{ d.propuesta }}</td>
          <td>{{ d.llm?.accion ?? (d.llm_valido === false ? 'inválida' : '—') }}</td>
          <td>{{ d.llm ? d.llm.confianza.toFixed(2) : '—' }}</td>
          <td :class="claseAccion(d.accion_final)"><strong>{{ d.accion_final }}</strong></td>
          <td>{{ d.latencia_ms ? `${(d.latencia_ms / 1000).toFixed(1)} s` : '—' }}</td>
          <td>{{ d.errores?.length ?? 0 }}</td>
        </tr>
      </tbody>
    </table>

    <article v-if="detalle" class="detalle">
      <h3>Decisión #{{ detalle.id }}: vela {{ detalle.vela_fecha }} →
        <span :class="claseAccion(detalle.accion_final)">{{ detalle.accion_final }}</span></h3>
      <p class="nota">Modelo {{ detalle.version_modelo }} · prompt {{ detalle.prompt_version ?? '—' }} · registrada {{ detalle.creado }} ·
        dato con {{ detalle.entradas.antiguedad_h }} h de antigüedad · GET /api/decisiones/{{ detalle.id }}</p>

      <div class="pasos">
        <section>
          <h4>1 · Entradas</h4>
          <p>Pronóstico: <strong>{{ pct(detalle.entradas.pronostico) }}</strong></p>
          <details><summary>24 variables exactas</summary>
            <table class="tabla"><tbody>
              <tr v-for="(v, k) in detalle.entradas.variables" :key="k"><td>{{ k }}</td><td>{{ valor(v) }}</td></tr>
            </tbody></table>
          </details>
        </section>

        <section>
          <h4>2 · Reglas → {{ detalle.propuesta.accion }}</h4>
          <p class="nota">{{ detalle.propuesta.motivo }} · {{ detalle.propuesta.detalle }}</p>
          <ul class="checks">
            <li v-for="c in detalle.propuesta.condiciones" :key="c.nombre" :class="c.cumple ? 'sube' : 'baja'">
              {{ c.cumple ? '✔' : '✘' }} {{ c.nombre }} <span class="nota">({{ valor(c.valor) }} vs {{ valor(c.umbral) }})</span>
            </li>
          </ul>
          <p v-if="detalle.propuesta.stop_loss">SL {{ usd.format(detalle.propuesta.stop_loss) }} · TP {{ usd.format(detalle.propuesta.take_profit ?? 0) }}</p>
        </section>

        <section>
          <h4>3 · LLM ({{ detalle.validacion.valida ? 'JSON válido' : 'respuesta inválida' }})</h4>
          <p v-if="detalle.validacion.decision">
            {{ detalle.validacion.decision.accion }} · confianza {{ detalle.validacion.decision.confianza }}<br />
            <em>«{{ detalle.validacion.decision.justificacion }}»</em>
          </p>
          <p v-if="detalle.validacion.tipo_error" class="baja">{{ detalle.validacion.tipo_error }}: {{ detalle.validacion.motivo }}</p>
          <p class="nota">Política: {{ detalle.validacion.politica }}</p>
          <details v-if="detalle.respuesta_llm"><summary>Respuesta cruda</summary><pre>{{ detalle.respuesta_llm }}</pre></details>
          <details v-if="detalle.prompt"><summary>Prompt enviado</summary>
            <pre v-for="(m, i) in detalle.prompt" :key="i">[{{ m.role }}] {{ m.content }}</pre></details>
        </section>

        <section>
          <h4>4 · Motor de riesgo {{ detalle.riesgo.aprobado === null ? '(sin orden que evaluar)' : detalle.riesgo.aprobado ? '→ aprobada' : '→ rechazada' }}</h4>
          <ul class="checks">
            <li v-for="v in detalle.riesgo.verificaciones" :key="v.nombre" :class="v.aprobado ? 'sube' : 'baja'">
              {{ v.aprobado ? '✔' : '✘' }} {{ v.nombre }} <span class="nota">{{ v.motivo }}</span>
            </li>
          </ul>
        </section>

        <section>
          <h4>5 · Orden Paper y ejecuciones</h4>
          <p v-if="detalle.orden">{{ detalle.orden.lado }} {{ detalle.orden.cantidad.toFixed(6) }} BTC para la próxima apertura ·
            {{ detalle.orden.motivo }}<template v-if="detalle.orden.riesgo_planeado"> · riesgo planeado {{ usd.format(detalle.orden.riesgo_planeado) }}</template></p>
          <p v-else class="nota">Sin orden.</p>
          <p v-for="(o, i) in detalle.operaciones" :key="i">Ejecutada: {{ o.lado }} {{ o.cantidad }} @ {{ o.precio }} ({{ o.motivo }})</p>
          <p v-if="detalle.errores?.length" class="baja">Errores: {{ detalle.errores.map((x) => `${x.fuente}: ${x.error}`).join(' · ') }}</p>
        </section>
      </div>
    </article>
  </section>
</template>

<style scoped>
.seleccionable tbody tr { cursor: pointer; }
.seleccionable tbody tr.activa { background: color-mix(in srgb, var(--acento) 14%, transparent); }
.seleccionable tbody tr:focus-visible { outline: 2px solid var(--acento); }
.detalle { border-top: 1px solid var(--borde); padding-top: 12px; display: grid; gap: 8px; }
.detalle h3 { font-size: 1rem; margin: 0; }
.pasos { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }
.pasos section { border: 1px solid var(--borde); border-radius: 10px; padding: 10px 12px; }
.pasos h4 { margin: 0 0 6px; font-size: 0.9rem; }
.pasos p { margin: 4px 0; font-size: 0.88rem; }
.checks { list-style: none; padding: 0; margin: 0; font-size: 0.85rem; display: grid; gap: 2px; }
pre { white-space: pre-wrap; font-size: 0.75rem; background: var(--fondo); padding: 8px; border-radius: 6px; max-height: 240px; overflow: auto; }
</style>

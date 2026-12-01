"""Modelo de pronóstico versionado con model card.

Cada versión vive en backend/modelos/<versión>/:
    model_card.json     versión, fecha, variables (orden), métricas por conjunto, fechas de corte,
                        versiones de librerías, SHA-256 de cada archivo y un caso de prueba
    modelo.pkl          estimador elegido en VA (scikit-learn)
    escalador.pkl       StandardScaler ajustado SOLO con TR
    modelo_lineal.pkl   referencia lineal (para comparar en el backtest)

Seguridad: un .pkl puede ejecutar código al cargarse. Se verifica el SHA-256 declarado en la
model card ANTES de llamar a joblib.load; un archivo alterado o sustituido no se carga.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn

from ..errors import ModeloError
from ..features.indicadores import COLUMNAS

log = logging.getLogger("agente.modelo")

DIA_MS = 86_400_000
TIPOS_SOPORTADOS = {"sklearn"}
CAMPOS_CARD = {"version", "tipo", "sintetico", "simbolo", "intervalo", "columnas", "objetivo", "archivos",
               "versiones", "caso_prueba"}
TOLERANCIA_CASO = 1e-9
ARCHIVOS_OBLIGATORIOS = ("modelo", "escalador")


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 16), b""):
            h.update(bloque)
    return h.hexdigest()


def _menor(version: str) -> str:
    """'1.5.2' -> '1.5'. Se exige igual MAYOR.MENOR de scikit-learn para cargar el pickle."""
    return ".".join(version.split(".")[:2])


@dataclass(frozen=True)
class ModeloCargado:
    directorio: Path
    card: dict[str, Any]
    modelo: Any
    escalador: Any
    lineal: Any = None

    @property
    def contrato(self) -> dict[str, Any]:  # nombre usado por versiones anteriores
        return self.card

    @property
    def version(self) -> str:
        return self.card["version"]

    @property
    def n_variables(self) -> int:
        return len(self.card["columnas"])

    def _validar_x(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if x.ndim == 1:
            x = x.reshape(1, -1)
        if x.shape[1] != self.n_variables:
            raise ModeloError(f"Entrada con {x.shape[1]} variables; la model card exige {self.n_variables}")
        if not np.isfinite(x).all():
            raise ModeloError("Entrada con valores no finitos; revise las velas usadas")
        return x

    def predecir_lote(self, x: np.ndarray, cual: str = "modelo") -> np.ndarray:
        x = self._validar_x(x)
        est = self.modelo if cual == "modelo" else self.lineal
        if est is None:
            raise ModeloError(f"El estimador '{cual}' no está disponible en esta versión")
        y = np.ravel(est.predict(self.escalador.transform(x))).astype(float)
        if not np.isfinite(y).all():
            raise ModeloError("El modelo devolvió valores no finitos")
        return y

    def predecir(self, x: np.ndarray) -> float:
        """x: vector con las variables en el orden de la model card. Devuelve y estimado."""
        y = float(self.predecir_lote(x)[0])
        if not math.isfinite(y):
            raise ModeloError("El modelo devolvió un valor no finito")
        return y

    def autoverificar(self) -> dict[str, Any]:
        """Repite el caso de prueba y confirma que los archivos no cambiaron en disco."""
        for clave, info in self.card["archivos"].items():
            if sha256(self.directorio / info["nombre"]) != info["sha256"]:
                raise ModeloError(f"El archivo '{info['nombre']}' ({clave}) cambió en disco desde que se cargó")
        caso = self.card["caso_prueba"]
        obtenido = self.predecir(np.array(caso["entrada"], dtype=float))
        diferencia = abs(obtenido - float(caso["salida_esperada"]))
        if diferencia > TOLERANCIA_CASO:
            raise ModeloError(f"Caso de prueba no coincide: esperado {caso['salida_esperada']}, "
                              f"obtenido {obtenido} (diferencia {diferencia:.3e})")
        return {"caso_prueba": "ok", "salida_esperada": caso["salida_esperada"], "salida_obtenida": obtenido,
                "diferencia": diferencia, "tolerancia": TOLERANCIA_CASO, "hashes": "ok"}

    def resumen(self) -> dict[str, Any]:
        c = self.card
        return {"version": c["version"], "tipo": c["tipo"], "estimador": c.get("estimador"),
                "sintetico": c["sintetico"], "simbolo": c["simbolo"], "intervalo": c["intervalo"],
                "n_variables": self.n_variables, "columnas": c["columnas"], "objetivo": c["objetivo"],
                "descripcion": c.get("descripcion", ""), "metricas": c.get("metricas"),
                "cortes": c.get("cortes"), "creado": c.get("creado")}


def _leer_card(directorio: Path) -> dict[str, Any]:
    ruta = directorio / "model_card.json"
    if not ruta.is_file():
        raise ModeloError(f"No existe {ruta}. Entrene el modelo con: python -m scripts.entrenar_modelo, o genere "
                          f"uno sintético con: python -m scripts.exportar_modelo --sintetico")
    try:
        card = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ModeloError(f"model_card.json no es JSON válido (línea {e.lineno}): {e.msg}") from e
    faltan = CAMPOS_CARD - card.keys()
    if faltan:
        raise ModeloError(f"A la model card le faltan campos: {', '.join(sorted(faltan))}")
    if card["tipo"] not in TIPOS_SOPORTADOS:
        raise ModeloError(f"Tipo de modelo '{card['tipo']}' no soportado. Soportados: {sorted(TIPOS_SOPORTADOS)}")
    if card["intervalo"] != "1d":
        raise ModeloError(f"Solo se admiten modelos diarios; la model card dice '{card['intervalo']}'")
    if card["columnas"] != COLUMNAS:
        raise ModeloError(f"Orden de columnas distinto al de features/indicadores.py. Se esperaba {COLUMNAS}")
    if len(card["caso_prueba"].get("entrada", [])) != len(COLUMNAS):
        raise ModeloError("El caso de prueba no tiene una entrada por variable")
    for clave in ARCHIVOS_OBLIGATORIOS:
        if clave not in card["archivos"]:
            raise ModeloError(f"La model card no declara el archivo '{clave}'")
    return card


def cargar(directorio: Path) -> ModeloCargado:
    directorio = Path(directorio)
    card = _leer_card(directorio)

    requerida = card["versiones"].get("scikit-learn", "")
    if _menor(requerida) != _menor(sklearn.__version__):
        raise ModeloError(f"El modelo se guardó con scikit-learn {requerida} y aquí hay {sklearn.__version__}. "
                          f"Instale scikit-learn=={requerida} para cargarlo de forma confiable.")

    objetos: dict[str, Any] = {}
    for clave, info in card["archivos"].items():
        ruta = (directorio / info["nombre"]).resolve()
        if ruta.parent != directorio.resolve():
            raise ModeloError(f"El archivo '{info['nombre']}' debe estar dentro de {directorio}")
        if not ruta.is_file():
            raise ModeloError(f"Falta el archivo {ruta}")
        real = sha256(ruta)
        if real != info["sha256"]:
            raise ModeloError(f"SHA-256 de '{info['nombre']}' no coincide con la model card "
                              f"(esperado {info['sha256'][:12]}…, real {real[:12]}…). No se carga.")
        objetos[clave] = joblib.load(ruta)  # seguro solo después de verificar el hash

    n = len(card["columnas"])
    for clave, obj in objetos.items():
        n_in = getattr(obj, "n_features_in_", None)
        if n_in != n:
            raise ModeloError(f"El {clave} espera {n_in} variables y la model card declara {n}")
    if not hasattr(objetos["modelo"], "predict") or not hasattr(objetos["escalador"], "transform"):
        raise ModeloError("El modelo debe tener .predict y el escalador .transform")

    m = ModeloCargado(directorio, card, objetos["modelo"], objetos["escalador"], objetos.get("modelo_lineal"))
    m.autoverificar()
    log.info("Modelo %s cargado desde %s (sintético=%s)", card["version"], directorio, card["sintetico"])
    return m


def escribir_card(directorio: Path, *, version: str, simbolo: str, sintetico: bool, descripcion: str,
                  estimador: str, extra: dict | None = None, semilla_caso: int = 42) -> dict[str, Any]:
    """Genera model_card.json con hashes y un caso de prueba determinista a partir de los .pkl del directorio."""
    directorio = Path(directorio)
    modelo = joblib.load(directorio / "modelo.pkl")
    escalador = joblib.load(directorio / "escalador.pkl")
    rng = np.random.default_rng(semilla_caso)
    # Caso de prueba realista: variables en el rango típico (rendimientos ~3 %, RSI ~50).
    entrada = np.concatenate([rng.normal(0, 0.03, 20), [rng.normal(0, 0.05)], [abs(rng.normal(0.03, 0.01))],
                              [rng.uniform(30, 70)], [abs(rng.normal(0.04, 0.01))]])
    salida = float(np.ravel(modelo.predict(escalador.transform(entrada.reshape(1, -1))))[0])
    archivos = {k: {"nombre": f"{k}.pkl", "sha256": sha256(directorio / f"{k}.pkl")}
                for k in ("modelo", "escalador", "modelo_lineal") if (directorio / f"{k}.pkl").is_file()}
    card = {
        "version": version, "tipo": "sklearn", "estimador": estimador, "sintetico": sintetico,
        "descripcion": descripcion, "simbolo": simbolo, "intervalo": "1d", "columnas": COLUMNAS,
        "objetivo": "y_t = P_{t+1} / P_t - 1 (rendimiento simple del siguiente día, cierre a cierre)",
        "entradas": "Variables calculadas con velas diarias CERRADAS y consecutivas hasta t (UTC); "
                    "ver backend/app/features/indicadores.py",
        "archivos": archivos,
        "versiones": {"scikit-learn": sklearn.__version__, "numpy": np.__version__, "joblib": joblib.__version__},
        "caso_prueba": {"semilla": semilla_caso, "entrada": entrada.tolist(), "salida_esperada": salida},
        "creado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        **(extra or {}),
    }
    (directorio / "model_card.json").write_text(json.dumps(card, indent=2, ensure_ascii=False), encoding="utf-8")
    return card

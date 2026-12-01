"""Modelo de pronóstico versionado con contrato de variables.

Cada versión del modelo vive en su propia carpeta con tres archivos:
    contrato.json   descripción, orden de variables, versiones y SHA-256 de cada archivo
    modelo.pkl      estimador con .predict (p. ej. LinearRegression de la práctica)
    escalador.pkl   StandardScaler ajustado solo con TR

Seguridad: un .pkl puede ejecutar código al cargarse. Por eso se verifica el SHA-256
declarado en el contrato ANTES de llamar a joblib.load. El contrato viaja en el repositorio
con el modelo; un archivo alterado o sustituido no se carga.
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

log = logging.getLogger("agente.modelo")

DIA_MS = 86_400_000
TIPOS_SOPORTADOS = {"sklearn"}  # el modelo profundo (ONNX) se agregará cuando exista
CAMPOS_CONTRATO = {"version", "tipo", "sintetico", "simbolo", "intervalo", "n_rezagos", "columnas",
                   "objetivo", "archivos", "versiones", "caso_prueba"}
TOLERANCIA_CASO = 1e-9


class ModeloError(Exception):
    """El modelo o su contrato no son válidos; el pronóstico no se puede emitir."""


class DatosInsuficientesError(Exception):
    """Las velas disponibles no permiten construir las variables del contrato."""


def columnas_esperadas(n: int) -> list[str]:
    """Mismo orden que la práctica: r_t-0 (el más reciente) … r_t-(n-1)."""
    return [f"r_t-{k}" for k in range(n)]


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
    contrato: dict[str, Any]
    modelo: Any
    escalador: Any

    @property
    def n_rezagos(self) -> int:
        return int(self.contrato["n_rezagos"])

    def predecir(self, x: np.ndarray) -> float:
        """x: vector de n_rezagos rendimientos en el orden del contrato. Devuelve y estimado."""
        x = np.asarray(x, dtype=float)
        if x.shape != (self.n_rezagos,):
            raise ModeloError(f"Entrada con forma {x.shape}; el contrato exige ({self.n_rezagos},)")
        if not np.isfinite(x).all():
            raise ModeloError("Entrada con valores no finitos; revise las velas usadas")
        y = float(np.ravel(self.modelo.predict(self.escalador.transform(x.reshape(1, -1))))[0])
        if not math.isfinite(y):
            raise ModeloError("El modelo devolvió un valor no finito")
        return y

    def autoverificar(self) -> dict[str, Any]:
        """Repite el caso de prueba del contrato y confirma que los archivos no cambiaron en disco."""
        for clave, info in self.contrato["archivos"].items():
            if sha256(self.directorio / info["nombre"]) != info["sha256"]:
                raise ModeloError(f"El archivo '{info['nombre']}' ({clave}) cambió en disco desde que se cargó")
        caso = self.contrato["caso_prueba"]
        obtenido = self.predecir(np.array(caso["entrada"], dtype=float))
        diferencia = abs(obtenido - float(caso["salida_esperada"]))
        if diferencia > TOLERANCIA_CASO:
            raise ModeloError(f"Caso de prueba no coincide: esperado {caso['salida_esperada']}, "
                              f"obtenido {obtenido} (diferencia {diferencia:.3e})")
        return {"caso_prueba": "ok", "salida_esperada": caso["salida_esperada"], "salida_obtenida": obtenido,
                "diferencia": diferencia, "tolerancia": TOLERANCIA_CASO, "hashes": "ok"}

    def resumen(self) -> dict[str, Any]:
        c = self.contrato
        return {"version": c["version"], "tipo": c["tipo"], "sintetico": c["sintetico"],
                "simbolo": c["simbolo"], "intervalo": c["intervalo"], "n_rezagos": c["n_rezagos"],
                "objetivo": c["objetivo"], "descripcion": c.get("descripcion", ""),
                "metricas_va": c.get("metricas_va"), "creado": c.get("creado")}


def _leer_contrato(directorio: Path) -> dict[str, Any]:
    ruta = directorio / "contrato.json"
    if not ruta.is_file():
        raise ModeloError(f"No existe {ruta}. Copie el modelo exportado de la práctica o genere el sintético "
                          f"con: python -m scripts.exportar_modelo --sintetico")
    try:
        contrato = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ModeloError(f"contrato.json no es JSON válido (línea {e.lineno}): {e.msg}") from e
    faltan = CAMPOS_CONTRATO - contrato.keys()
    if faltan:
        raise ModeloError(f"Al contrato le faltan campos: {', '.join(sorted(faltan))}")
    if contrato["tipo"] not in TIPOS_SOPORTADOS:
        raise ModeloError(f"Tipo de modelo '{contrato['tipo']}' no soportado. Soportados: {sorted(TIPOS_SOPORTADOS)}")
    if contrato["intervalo"] != "1d":
        raise ModeloError(f"Solo se admiten modelos diarios; el contrato dice '{contrato['intervalo']}'")
    n = contrato["n_rezagos"]
    if not isinstance(n, int) or n < 1:
        raise ModeloError(f"n_rezagos debe ser entero positivo; vale {n!r}")
    if contrato["columnas"] != columnas_esperadas(n):
        raise ModeloError(f"Orden de columnas distinto al de la práctica. Se esperaba {columnas_esperadas(n)}")
    if len(contrato["caso_prueba"].get("entrada", [])) != n:
        raise ModeloError("El caso de prueba no tiene n_rezagos valores de entrada")
    for clave in ("modelo", "escalador"):
        if clave not in contrato["archivos"]:
            raise ModeloError(f"El contrato no declara el archivo '{clave}'")
    return contrato


def cargar(directorio: Path) -> ModeloCargado:
    directorio = Path(directorio)
    contrato = _leer_contrato(directorio)

    requerida = contrato["versiones"].get("scikit-learn", "")
    if _menor(requerida) != _menor(sklearn.__version__):
        raise ModeloError(f"El modelo se guardó con scikit-learn {requerida} y aquí hay {sklearn.__version__}. "
                          f"Instale scikit-learn=={requerida} para cargarlo de forma confiable.")

    objetos: dict[str, Any] = {}
    for clave in ("modelo", "escalador"):
        info = contrato["archivos"][clave]
        ruta = (directorio / info["nombre"]).resolve()
        if ruta.parent != directorio.resolve():
            raise ModeloError(f"El archivo '{info['nombre']}' debe estar dentro de {directorio}")
        if not ruta.is_file():
            raise ModeloError(f"Falta el archivo {ruta}")
        real = sha256(ruta)
        if real != info["sha256"]:
            raise ModeloError(f"SHA-256 de '{info['nombre']}' no coincide con el contrato "
                              f"(esperado {info['sha256'][:12]}…, real {real[:12]}…). No se carga.")
        objetos[clave] = joblib.load(ruta)  # seguro solo después de verificar el hash

    n = contrato["n_rezagos"]
    for clave, obj in objetos.items():
        n_in = getattr(obj, "n_features_in_", None)
        if n_in != n:
            raise ModeloError(f"El {clave} espera {n_in} variables y el contrato declara {n}")
    if not hasattr(objetos["modelo"], "predict") or not hasattr(objetos["escalador"], "transform"):
        raise ModeloError("El modelo debe tener .predict y el escalador .transform")

    m = ModeloCargado(directorio, contrato, objetos["modelo"], objetos["escalador"])
    m.autoverificar()
    log.info("Modelo %s cargado desde %s (sintético=%s)", contrato["version"], directorio, contrato["sintetico"])
    return m


def construir_entrada(velas: list[dict], n_rezagos: int) -> dict[str, Any]:
    """Arma r_t-0 … r_t-(n-1) con los últimos n+1 cierres de velas diarias CERRADAS y consecutivas.

    No se rellenan huecos: si falta un día dentro de la ventana, se rechaza (igual que la práctica).
    """
    cerradas = sorted((v for v in velas if v.get("cerrada")), key=lambda v: v["apertura_ms"])
    necesarias = n_rezagos + 1
    if len(cerradas) < necesarias:
        raise DatosInsuficientesError(f"Se necesitan {necesarias} velas diarias cerradas y hay {len(cerradas)}")
    ventana = cerradas[-necesarias:]
    for a, b in zip(ventana, ventana[1:]):
        if b["apertura_ms"] - a["apertura_ms"] != DIA_MS:
            raise DatosInsuficientesError(
                f"Hueco de calendario entre {_fecha(a['apertura_ms'])} y {_fecha(b['apertura_ms'])}; "
                f"no se rellena, el pronóstico no se emite")
    cierres = np.array([v["close"] for v in ventana], dtype=float)
    if not np.isfinite(cierres).all() or (cierres <= 0).any():
        raise DatosInsuficientesError("Hay cierres no válidos (no finitos o ≤ 0) en la ventana")
    r = cierres[1:] / cierres[:-1] - 1          # cronológico: r_{t-(n-1)} … r_t
    x = r[::-1].copy()                          # orden del contrato: r_t-0 primero
    ultima = ventana[-1]
    return {"x": x, "precio_t": float(cierres[-1]), "apertura_t_ms": int(ultima["apertura_ms"]),
            "primera_fecha_precio": _fecha(ventana[0]["apertura_ms"]), "ultima_fecha_precio": _fecha(ultima["apertura_ms"])}


def _fecha(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).date().isoformat()


def escribir_contrato(directorio: Path, *, version: str, simbolo: str, n_rezagos: int, sintetico: bool,
                      descripcion: str, metricas_va: dict | None = None, extra: dict | None = None,
                      semilla_caso: int = 42) -> dict[str, Any]:
    """Genera contrato.json a partir de modelo.pkl y escalador.pkl ya presentes en `directorio`.

    Calcula los hashes y un caso de prueba determinista (entrada fija → salida esperada) que
    el backend repetirá al arrancar y en /api/modelo/verificar.
    """
    directorio = Path(directorio)
    modelo = joblib.load(directorio / "modelo.pkl")
    escalador = joblib.load(directorio / "escalador.pkl")
    entrada = np.random.default_rng(semilla_caso).normal(0, 0.03, n_rezagos)
    salida = float(np.ravel(modelo.predict(escalador.transform(entrada.reshape(1, -1))))[0])
    contrato = {
        "version": version, "tipo": "sklearn", "sintetico": sintetico, "descripcion": descripcion,
        "simbolo": simbolo, "intervalo": "1d", "n_rezagos": n_rezagos, "columnas": columnas_esperadas(n_rezagos),
        "objetivo": "y_t = P_{t+1} / P_t - 1 (rendimiento simple del siguiente día)",
        "entradas": "r_t-k = P_{t-k} / P_{t-k-1} - 1, con velas diarias cerradas y consecutivas (UTC)",
        "archivos": {k: {"nombre": f"{k}.pkl", "sha256": sha256(directorio / f"{k}.pkl")}
                     for k in ("modelo", "escalador")},
        "versiones": {"scikit-learn": sklearn.__version__, "numpy": np.__version__, "joblib": joblib.__version__},
        "caso_prueba": {"semilla": semilla_caso, "entrada": entrada.tolist(), "salida_esperada": salida},
        "metricas_va": metricas_va,
        "creado": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        **(extra or {}),
    }
    (directorio / "contrato.json").write_text(json.dumps(contrato, indent=2, ensure_ascii=False), encoding="utf-8")
    return contrato

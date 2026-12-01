"""Persistencia SQLite del agente Paper.

Tablas
    bitacora     eventos de seguridad y de control (bloqueos, iniciar/pausar/detener, errores)
    estado       estado del portafolio Paper y del agente (clave → JSON)
    decisiones   UNA fila por (símbolo, vela): todo lo necesario para reconstruir la decisión
    operaciones  órdenes Paper ejecutadas (compras y ventas simuladas)
    rechazos     cada verificación de riesgo rechazada, con su motivo

Idempotencia: UNIQUE(simbolo, vela_ms) en `decisiones`. La decisión, el nuevo estado y sus
operaciones se escriben en UNA transacción; si la vela ya existe, no se escribe nada.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

ESQUEMA = """
CREATE TABLE IF NOT EXISTS bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    tipo TEXT NOT NULL,
    nivel TEXT NOT NULL,
    detalle_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS estado (
    clave TEXT PRIMARY KEY,
    valor_json TEXT NOT NULL,
    actualizado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisiones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    simbolo TEXT NOT NULL,
    vela_ms INTEGER NOT NULL,
    vela_fecha TEXT NOT NULL,
    creado TEXT NOT NULL,
    version_modelo TEXT,
    prompt_version TEXT,
    entradas_json TEXT NOT NULL,
    prompt TEXT,
    respuesta_llm TEXT,
    validacion_json TEXT,
    propuesta_json TEXT NOT NULL,
    riesgo_json TEXT NOT NULL,
    accion_final TEXT NOT NULL,
    orden_json TEXT,
    eventos_json TEXT,
    latencia_ms REAL,
    errores_json TEXT,
    UNIQUE (simbolo, vela_ms)
);
CREATE TABLE IF NOT EXISTS operaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES decisiones(id),
    simbolo TEXT NOT NULL,
    lado TEXT NOT NULL CHECK (lado IN ('COMPRA', 'VENTA')),
    fecha TEXT NOT NULL,
    precio REAL NOT NULL,
    cantidad REAL NOT NULL,
    comision REAL NOT NULL,
    deslizamiento REAL NOT NULL,
    motivo TEXT NOT NULL,
    detalle_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rechazos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES decisiones(id),
    ts TEXT NOT NULL,
    verificacion TEXT NOT NULL,
    motivo TEXT NOT NULL
);
"""

CAMPOS_JSON = ("entradas_json", "validacion_json", "propuesta_json", "riesgo_json", "orden_json",
               "eventos_json", "errores_json")


def ahora_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _json(v: Any) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False, default=str)


class Almacen:
    def __init__(self, ruta: Path | str):
        self.ruta = str(ruta)
        if self.ruta != ":memory:":
            Path(self.ruta).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.ruta, check_same_thread=False, isolation_level=None)
        self._con.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._con.executescript(ESQUEMA)

    def cerrar(self) -> None:
        with self._lock:
            self._con.close()

    # ---- bitácora -------------------------------------------------------------------------
    def registrar_evento(self, tipo: str, detalle: dict, nivel: str = "INFO") -> None:
        with self._lock:
            self._con.execute("INSERT INTO bitacora (ts, tipo, nivel, detalle_json) VALUES (?, ?, ?, ?)",
                              (ahora_iso(), tipo, nivel, _json(detalle)))

    def eventos(self, limite: int = 50, tipo: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM bitacora", []
        if tipo:
            sql, args = sql + " WHERE tipo = ?", [tipo]
        with self._lock:
            filas = self._con.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limite)).fetchall()
        return [{**dict(f), "detalle": json.loads(f["detalle_json"])} for f in filas]

    # ---- estado ---------------------------------------------------------------------------
    def leer_estado(self, clave: str) -> Any | None:
        with self._lock:
            f = self._con.execute("SELECT valor_json FROM estado WHERE clave = ?", (clave,)).fetchone()
        return json.loads(f["valor_json"]) if f else None

    def guardar_estado(self, clave: str, valor: Any) -> None:
        with self._lock:
            self._guardar_estado(clave, valor)

    def _guardar_estado(self, clave: str, valor: Any) -> None:
        self._con.execute("INSERT INTO estado (clave, valor_json, actualizado) VALUES (?, ?, ?) "
                          "ON CONFLICT(clave) DO UPDATE SET valor_json = excluded.valor_json, "
                          "actualizado = excluded.actualizado", (clave, _json(valor), ahora_iso()))

    # ---- decisiones -----------------------------------------------------------------------
    def vela_procesada(self, simbolo: str, vela_ms: int) -> bool:
        with self._lock:
            return self._con.execute("SELECT 1 FROM decisiones WHERE simbolo = ? AND vela_ms = ?",
                                     (simbolo, vela_ms)).fetchone() is not None

    def guardar_decision(self, registro: dict, estados: dict[str, Any] | None = None) -> int | None:
        """Escribe decisión + operaciones + rechazos + estado en una sola transacción.

        Devuelve el id nuevo, o None si esa vela ya estaba procesada (idempotencia).
        """
        with self._lock:
            try:
                self._con.execute("BEGIN IMMEDIATE")
                cur = self._con.execute(
                    "INSERT OR IGNORE INTO decisiones (simbolo, vela_ms, vela_fecha, creado, version_modelo, "
                    "prompt_version, entradas_json, prompt, respuesta_llm, validacion_json, propuesta_json, "
                    "riesgo_json, accion_final, orden_json, eventos_json, latencia_ms, errores_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (registro["simbolo"], registro["vela_ms"], registro["vela_fecha"], ahora_iso(),
                     registro.get("version_modelo"), registro.get("prompt_version"), _json(registro["entradas"]),
                     registro.get("prompt"), registro.get("respuesta_llm"), _json(registro.get("validacion")),
                     _json(registro["propuesta"]), _json(registro["riesgo"]), registro["accion_final"],
                     _json(registro.get("orden")), _json(registro.get("eventos")), registro.get("latencia_ms"),
                     _json(registro.get("errores"))))
                if cur.rowcount == 0:
                    self._con.execute("ROLLBACK")
                    return None
                did = cur.lastrowid
                for op in registro.get("operaciones", []):
                    self._con.execute(
                        "INSERT INTO operaciones (decision_id, simbolo, lado, fecha, precio, cantidad, comision, "
                        "deslizamiento, motivo, detalle_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (did, registro["simbolo"], op["lado"], op["fecha"], op["precio"], op["cantidad"],
                         op["comision"], op["deslizamiento"], op["motivo"], _json(op)))
                for v in registro["riesgo"].get("verificaciones", []):
                    if not v["aprobado"]:
                        self._con.execute("INSERT INTO rechazos (decision_id, ts, verificacion, motivo) "
                                          "VALUES (?, ?, ?, ?)", (did, ahora_iso(), v["nombre"], v["motivo"]))
                for clave, valor in (estados or {}).items():
                    self._guardar_estado(clave, valor)
                self._con.execute("COMMIT")
                return did
            except sqlite3.Error:
                self._con.execute("ROLLBACK")
                raise

    @staticmethod
    def _decodificar(f: sqlite3.Row) -> dict:
        d = dict(f)
        for c in CAMPOS_JSON:
            d[c.removesuffix("_json")] = json.loads(d.pop(c)) if d.get(c) else None
        return d

    def decision(self, did: int) -> dict | None:
        with self._lock:
            f = self._con.execute("SELECT * FROM decisiones WHERE id = ?", (did,)).fetchone()
            if not f:
                return None
            ops = self._con.execute("SELECT * FROM operaciones WHERE decision_id = ? ORDER BY id", (did,)).fetchall()
            rech = self._con.execute("SELECT * FROM rechazos WHERE decision_id = ? ORDER BY id", (did,)).fetchall()
        d = self._decodificar(f)
        d["operaciones"] = [{**dict(o), "detalle": json.loads(o["detalle_json"])} for o in ops]
        for o in d["operaciones"]:
            o.pop("detalle_json")
        d["rechazos"] = [dict(r) for r in rech]
        return d

    def decisiones(self, limite: int = 50) -> list[dict]:
        with self._lock:
            filas = self._con.execute(
                "SELECT id, simbolo, vela_fecha, creado, accion_final, version_modelo, latencia_ms, "
                "propuesta_json, validacion_json, errores_json FROM decisiones ORDER BY vela_ms DESC, id DESC LIMIT ?",
                (limite,)).fetchall()
        return [self._decodificar(f) for f in filas]

    def operaciones(self, limite: int = 200) -> list[dict]:
        with self._lock:
            filas = self._con.execute("SELECT * FROM operaciones ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
        return [{k: v for k, v in dict(f).items() if k != "detalle_json"} for f in filas]

    def rechazos(self, limite: int = 100) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self._con.execute("SELECT * FROM rechazos ORDER BY id DESC LIMIT ?", (limite,))]

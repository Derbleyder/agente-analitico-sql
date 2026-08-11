"""Agente analitico con loop de razonamiento ReAct, herramientas, memoria y trazabilidad.

Diseno:
- Registro de herramientas desacoplado del modelo (cada tool declara su JSON schema).
- Loop ReAct: el modelo razona, invoca herramientas, observa el resultado y continua
  hasta producir una respuesta final o agotar el maximo de iteraciones.
- Guardrails a nivel de herramienta: la tool de SQL solo acepta SELECT y limita filas.
- Memoria corta (turnos de la sesion) y larga (hechos persistidos en disco).
- Cada paso queda registrado en una traza auditable.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAX_ITERACIONES = 6


# --------------------------------------------------------------------------
# Registro de herramientas
# --------------------------------------------------------------------------
@dataclass
class Herramienta:
    nombre: str
    descripcion: str
    schema: dict
    funcion: Callable[..., Any]

    def ejecutar(self, **kwargs) -> str:
        try:
            return str(self.funcion(**kwargs))
        except Exception as e:
            return f"ERROR: {e}"


class RegistroHerramientas:
    def __init__(self) -> None:
        self._items: dict[str, Herramienta] = {}

    def registrar(self, h: Herramienta) -> None:
        self._items[h.nombre] = h

    def obtener(self, nombre: str) -> Herramienta | None:
        return self._items.get(nombre)

    def especificacion(self) -> list[dict]:
        """Formato de tool use de la API de Anthropic."""
        return [
            {"name": h.nombre, "description": h.descripcion, "input_schema": h.schema}
            for h in self._items.values()
        ]

    def __len__(self) -> int:
        return len(self._items)


# --------------------------------------------------------------------------
# Herramientas concretas
# --------------------------------------------------------------------------
SQL_PROHIBIDO = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|attach|pragma|replace)\b", re.I
)


def crear_tool_sql(db: str, limite: int = 100) -> Herramienta:
    def consultar_sql(consulta: str) -> str:
        # Guardrail: la herramienta es de solo lectura por construccion, no por confianza.
        if SQL_PROHIBIDO.search(consulta):
            return "ERROR: solo se permiten consultas de lectura (SELECT)."
        if not consulta.strip().lower().startswith(("select", "with")):
            return "ERROR: la consulta debe iniciar con SELECT o WITH."
        if ";" in consulta.strip().rstrip(";"):
            return "ERROR: no se permiten multiples sentencias."
        con = sqlite3.connect(db)
        try:
            cur = con.execute(consulta)
            columnas = [d[0] for d in cur.description]
            filas = cur.fetchmany(limite)
        finally:
            con.close()
        if not filas:
            return "Sin resultados."
        cabecera = " | ".join(columnas)
        cuerpo = "\n".join(" | ".join(str(v) for v in f) for f in filas)
        return f"{cabecera}\n{cuerpo}\n({len(filas)} filas)"

    return Herramienta(
        nombre="consultar_sql",
        descripcion=(
            "Ejecuta una consulta SELECT de solo lectura sobre la base analitica. "
            "Tablas disponibles: clientes(id, segmento, antiguedad_meses, renta, churn), "
            "campanas(id, cliente_id, canal, mes, contactado, acepto)."
        ),
        schema={
            "type": "object",
            "properties": {"consulta": {"type": "string", "description": "Consulta SQL SELECT"}},
            "required": ["consulta"],
        },
        funcion=consultar_sql,
    )


def crear_tool_calculadora() -> Herramienta:
    def calcular(expresion: str) -> str:
        if not re.fullmatch(r"[0-9\.\+\-\*/\(\)\s%]+", expresion):
            return "ERROR: la expresion contiene caracteres no permitidos."
        return str(round(eval(expresion, {"__builtins__": {}}, {}), 4))  # noqa: S307

    return Herramienta(
        nombre="calcular",
        descripcion="Evalua una expresion aritmetica simple. Usar para porcentajes y tasas.",
        schema={
            "type": "object",
            "properties": {"expresion": {"type": "string"}},
            "required": ["expresion"],
        },
        funcion=calcular,
    )


def crear_tool_memoria(memoria: "Memoria") -> Herramienta:
    def recordar(hecho: str) -> str:
        memoria.guardar_hecho(hecho)
        return f"Hecho almacenado: {hecho}"

    return Herramienta(
        nombre="recordar",
        descripcion="Guarda un hecho relevante en la memoria de largo plazo para futuras sesiones.",
        schema={
            "type": "object",
            "properties": {"hecho": {"type": "string"}},
            "required": ["hecho"],
        },
        funcion=recordar,
    )


# --------------------------------------------------------------------------
# Memoria
# --------------------------------------------------------------------------
@dataclass
class Memoria:
    ruta: Path
    corto_plazo: list[dict] = field(default_factory=list)

    def hechos(self) -> list[str]:
        if not self.ruta.exists():
            return []
        return json.loads(self.ruta.read_text(encoding="utf-8"))

    def guardar_hecho(self, hecho: str) -> None:
        actuales = self.hechos()
        if hecho not in actuales:
            actuales.append(hecho)
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            self.ruta.write_text(json.dumps(actuales, ensure_ascii=False, indent=2), encoding="utf-8")

    def contexto(self) -> str:
        h = self.hechos()
        return "Hechos recordados de sesiones anteriores:\n- " + "\n- ".join(h) if h else ""


# --------------------------------------------------------------------------
# Traza auditable
# --------------------------------------------------------------------------
@dataclass
class Traza:
    pasos: list[dict] = field(default_factory=list)
    inicio: float = field(default_factory=time.time)

    def registrar(self, tipo: str, detalle: dict) -> None:
        self.pasos.append({"t": round(time.time() - self.inicio, 3), "tipo": tipo, **detalle})

    def resumen(self) -> dict:
        return {
            "duracion_s": round(time.time() - self.inicio, 3),
            "iteraciones": sum(p["tipo"] == "modelo" for p in self.pasos),
            "herramientas_usadas": [p["herramienta"] for p in self.pasos if p["tipo"] == "tool"],
            "pasos": self.pasos,
        }


# --------------------------------------------------------------------------
# Agente
# --------------------------------------------------------------------------
SYSTEM = """Eres un analista de datos. Respondes preguntas de negocio consultando la base
analitica con las herramientas disponibles.

Reglas:
1. No inventes cifras: toda cifra debe provenir de una consulta ejecutada.
2. Consulta la base antes de concluir; si una consulta falla, corrigela y reintenta.
3. Usa la calculadora para tasas y porcentajes en lugar de calcularlos mentalmente.
4. Cuando el usuario exprese una preferencia estable, guardala con la herramienta recordar.
5. Responde en espanol, de forma breve, y explicita de que consulta sale cada cifra."""


class AgenteAnalitico:
    def __init__(self, db: str, memoria: str = "data/memoria.json", modelo: str = "claude-sonnet-4-6"):
        self.memoria = Memoria(Path(memoria))
        self.modelo = modelo
        self.herramientas = RegistroHerramientas()
        self.herramientas.registrar(crear_tool_sql(db))
        self.herramientas.registrar(crear_tool_calculadora())
        self.herramientas.registrar(crear_tool_memoria(self.memoria))

    # -- loop ReAct -------------------------------------------------------
    def ejecutar(self, pregunta: str) -> dict:
        traza = Traza()
        traza.registrar("pregunta", {"texto": pregunta})

        if not os.getenv("ANTHROPIC_API_KEY"):
            return self._modo_sin_llm(pregunta, traza)

        import anthropic

        cliente = anthropic.Anthropic()
        system = SYSTEM + ("\n\n" + self.memoria.contexto() if self.memoria.contexto() else "")
        mensajes: list[dict] = [{"role": "user", "content": pregunta}]

        for _ in range(MAX_ITERACIONES):
            r = cliente.messages.create(
                model=self.modelo,
                max_tokens=1500,
                system=system,
                tools=self.herramientas.especificacion(),
                messages=mensajes,
            )
            traza.registrar("modelo", {"stop_reason": r.stop_reason})
            mensajes.append({"role": "assistant", "content": r.content})

            if r.stop_reason != "tool_use":
                texto = "".join(b.text for b in r.content if b.type == "text").strip()
                traza.registrar("respuesta", {"texto": texto})
                return {"respuesta": texto, "traza": traza.resumen()}

            resultados = []
            for bloque in r.content:
                if bloque.type != "tool_use":
                    continue
                h = self.herramientas.obtener(bloque.name)
                salida = h.ejecutar(**bloque.input) if h else f"ERROR: herramienta {bloque.name} no existe"
                traza.registrar("tool", {"herramienta": bloque.name, "entrada": bloque.input,
                                         "salida": salida[:400]})
                resultados.append({"type": "tool_result", "tool_use_id": bloque.id, "content": salida})
            mensajes.append({"role": "user", "content": resultados})

        traza.registrar("limite", {"mensaje": "maximo de iteraciones alcanzado"})
        return {"respuesta": "No pude resolverlo dentro del limite de pasos.", "traza": traza.resumen()}

    # -- modo demostracion sin API key ------------------------------------
    def _modo_sin_llm(self, pregunta: str, traza: Traza) -> dict:
        """Ejecuta un plan fijo para que el proyecto sea reproducible sin credenciales."""
        sql = self.herramientas.obtener("consultar_sql")
        calc = self.herramientas.obtener("calcular")

        salida = sql.ejecutar(
            consulta="SELECT segmento, COUNT(*) AS clientes, SUM(churn) AS fugados "
                     "FROM clientes GROUP BY segmento ORDER BY fugados DESC"
        )
        traza.registrar("tool", {"herramienta": "consultar_sql", "entrada": "resumen por segmento",
                                 "salida": salida[:400]})

        lineas = [l for l in salida.splitlines()[1:] if "|" in l]
        detalle = []
        for linea in lineas:
            seg, total, fugados = [p.strip() for p in linea.split("|")]
            tasa = calc.ejecutar(expresion=f"{fugados}/{total}*100")
            traza.registrar("tool", {"herramienta": "calcular", "entrada": f"{fugados}/{total}*100",
                                     "salida": tasa})
            detalle.append(f"{seg}: {tasa}% de fuga ({fugados} de {total})")

        texto = ("Tasa de fuga por segmento (sin LLM, plan fijo de demostracion):\n- "
                 + "\n- ".join(detalle))
        traza.registrar("respuesta", {"texto": texto})
        return {"respuesta": texto, "traza": traza.resumen()}

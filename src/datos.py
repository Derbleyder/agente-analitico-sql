"""Genera la base analitica de demostracion (SQLite) con datos sinteticos reproducibles."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np

SEGMENTOS = ["FTTH", "HFC", "WTTH"]
CANALES = ["telefono", "whatsapp", "email"]


def construir(ruta: str = "data/analitica.db", n: int = 2000, semilla: int = 42) -> str:
    rng = np.random.default_rng(semilla)
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    Path(ruta).unlink(missing_ok=True)
    con = sqlite3.connect(ruta)

    con.execute("""CREATE TABLE clientes (
        id INTEGER PRIMARY KEY, segmento TEXT, antiguedad_meses INTEGER,
        renta REAL, churn INTEGER)""")
    con.execute("""CREATE TABLE campanas (
        id INTEGER PRIMARY KEY, cliente_id INTEGER, canal TEXT, mes INTEGER,
        contactado INTEGER, acepto INTEGER)""")

    segmento = rng.choice(SEGMENTOS, size=n, p=[0.45, 0.4, 0.15])
    antiguedad = rng.integers(1, 72, size=n)
    renta = np.round(rng.normal(95000, 30000, size=n).clip(35000, 250000), 0)
    # El churn depende del segmento, la antiguedad y la renta: relacion aprendible.
    base = np.where(segmento == "WTTH", 0.22, np.where(segmento == "HFC", 0.15, 0.09))
    prob = np.clip(base + (antiguedad < 13) * 0.08 - (renta > 120000) * 0.04, 0.01, 0.95)
    churn = (rng.random(n) < prob).astype(int)

    con.executemany(
        "INSERT INTO clientes VALUES (?,?,?,?,?)",
        [(i + 1, segmento[i], int(antiguedad[i]), float(renta[i]), int(churn[i])) for i in range(n)],
    )

    filas, cid = [], 1
    for i in range(n):
        for _ in range(int(rng.integers(0, 3))):
            canal = rng.choice(CANALES)
            contactado = int(rng.random() < 0.8)
            acepto = int(contactado and rng.random() < (0.35 if canal == "telefono" else 0.18))
            filas.append((cid, i + 1, canal, int(rng.integers(1, 13)), contactado, acepto))
            cid += 1
    con.executemany("INSERT INTO campanas VALUES (?,?,?,?,?,?)", filas)

    con.commit()
    con.close()
    return ruta


if __name__ == "__main__":
    print("Base creada en", construir())

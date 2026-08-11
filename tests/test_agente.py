import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.agente import AgenteAnalitico, Memoria, crear_tool_calculadora, crear_tool_sql
from src.datos import construir

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return construir(str(tmp_path_factory.mktemp("d") / "test.db"), n=300)


def test_sql_bloquea_escritura(db):
    t = crear_tool_sql(db)
    for peligrosa in ["DELETE FROM clientes", "DROP TABLE clientes", "UPDATE clientes SET churn=0"]:
        assert t.ejecutar(consulta=peligrosa).startswith("ERROR")


def test_sql_bloquea_multiples_sentencias(db):
    t = crear_tool_sql(db)
    assert t.ejecutar(consulta="SELECT 1; DROP TABLE clientes").startswith("ERROR")


def test_sql_permite_lectura(db):
    salida = crear_tool_sql(db).ejecutar(consulta="SELECT COUNT(*) AS n FROM clientes")
    assert "300" in salida


def test_calculadora_rechaza_codigo():
    t = crear_tool_calculadora()
    assert t.ejecutar(expresion="__import__('os').system('ls')").startswith("ERROR")
    assert t.ejecutar(expresion="(126/790)*100").startswith("15.9")


def test_memoria_persiste(tmp_path):
    m = Memoria(tmp_path / "mem.json")
    m.guardar_hecho("el usuario prefiere resultados en porcentaje")
    assert "porcentaje" in Memoria(tmp_path / "mem.json").contexto()


def test_agente_responde_y_deja_traza(db, tmp_path):
    a = AgenteAnalitico(db, memoria=str(tmp_path / "mem.json"))
    salida = a.ejecutar("cual es la tasa de fuga por segmento?")
    assert "fuga" in salida["respuesta"].lower()
    assert "consultar_sql" in salida["traza"]["herramientas_usadas"]
    assert salida["traza"]["pasos"], "la traza no puede estar vacia"


def test_registro_expone_schema(db, tmp_path):
    a = AgenteAnalitico(db, memoria=str(tmp_path / "mem.json"))
    spec = a.herramientas.especificacion()
    assert {s["name"] for s in spec} == {"consultar_sql", "calcular", "recordar"}
    assert all("input_schema" in s for s in spec)

"""CLI del agente. Uso:
    python -m src.main --pregunta "cual es la tasa de fuga por segmento?"
    python -m src.main --pregunta "..." --traza
"""
import argparse
import json
from pathlib import Path

from .agente import AgenteAnalitico
from .datos import construir

RAIZ = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser(description="Agente analitico con herramientas")
    ap.add_argument("--pregunta", required=True)
    ap.add_argument("--db", default=str(RAIZ / "data" / "analitica.db"))
    ap.add_argument("--traza", action="store_true", help="Imprime la traza completa de ejecucion")
    args = ap.parse_args()

    if not Path(args.db).exists():
        construir(args.db)

    agente = AgenteAnalitico(args.db, memoria=str(RAIZ / "data" / "memoria.json"))
    salida = agente.ejecutar(args.pregunta)

    print(f"\nRESPUESTA:\n{salida['respuesta']}\n")
    resumen = salida["traza"]
    print(f"Duracion: {resumen['duracion_s']}s | Herramientas: {resumen['herramientas_usadas']}")
    if args.traza:
        print(json.dumps(resumen, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

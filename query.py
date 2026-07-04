"""Prueba manual de recuperación, sin generación todavía.

Uso:
    python query.py "modelo de contrato de arrendamiento de garaje"

Sirve para validar que el índice local devuelve resultados razonables antes
de conectarlo al agente orquestador (siguiente módulo, fuera de este proyecto).
"""

import sys

if sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

import db
from embeddings import embed_batch, get_client

load_dotenv()


def main() -> None:
    if len(sys.argv) < 2:
        print('Uso: python query.py "tu pregunta aquí"')
        sys.exit(1)

    pregunta = sys.argv[1]

    voyage_client = get_client()
    [embedding] = embed_batch(voyage_client, [pregunta], input_type="query")

    conn = db.get_conn()
    cur = conn.cursor()
    resultados = db.search(cur, embedding, nivel_confidencialidad=None, top_k=5)
    cur.close()
    conn.close()

    print(f"\nResultados para: {pregunta!r}\n")
    for ruta, categoria, area, tipo, contenido, similitud in resultados:
        print(f"[{similitud:.3f}] {ruta}")
        print(f"  categoría: {categoria}  área: {area}  tipo: {tipo}")
        print(f"  fragmento: {contenido[:180]}...\n")


if __name__ == "__main__":
    main()

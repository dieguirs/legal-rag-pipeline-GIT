"""Orquesta la ingesta de Nivel 2 / Nivel 3: carpeta -> índice local.

Uso:
    python ingest.py

Lee NIVEL2_ROOT del .env, recorre todas las subcarpetas, extrae texto,
trocea, genera embeddings con Voyage y guarda todo en Postgres/pgvector.
Los ficheros que no se pueden procesar (formato no soportado o PDF que
parece escaneado) se listan en saltados.csv para revisarlos aparte.
"""

import csv
import os
import sys
from datetime import date
from pathlib import Path

if sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

import classify
import db
from chunking import chunk_text
from dedup import elegir_sin_duplicados
from embeddings import embed_batch, get_client
from extractors import extract_text

load_dotenv()

# Palabras clave por carpeta -> área de práctica. Los valores tienen que
# coincidir EXACTAMENTE con classify.AREAS_PRACTICA -- si no, filtrar por
# area_practica en las búsquedas deja de encontrar la mitad de los resultados
# (la heurística y la IA generarían valores distintos para la misma área).
AREA_PRACTICA_KEYWORDS = {
    "concursal": "concursal",
    "herencias": "civil",
    "laboral": "laboral",
    "pacto de socios": "mercantil",
    "fiscal": "fiscal",
    "contratos": "civil",
    "procedimientos judiciales": "procesal",
    "procedimientos administrativos": "administrativo",
}

assert set(AREA_PRACTICA_KEYWORDS.values()) <= set(classify.AREAS_PRACTICA), (
    "AREA_PRACTICA_KEYWORDS tiene valores que no están en classify.AREAS_PRACTICA"
)


def inferir_area_practica(ruta: Path) -> str | None:
    ruta_lower = str(ruta).lower()
    for clave, area in AREA_PRACTICA_KEYWORDS.items():
        if clave in ruta_lower:
            return area
    return None


# tipo_documento -> autoría por defecto. Heurística deterministica y auditable:
# los escritos jurídicos que produce el despacho sirven como modelo reutilizable;
# los documentos administrativos/de terceros no. Es un default best-effort
# (un contrato puede ser recibido), refinable si hace falta más precisión.
ORIGEN_POR_TIPO = {
    "demanda": "redactado_despacho",
    "contestacion": "redactado_despacho",
    "recurso": "redactado_despacho",
    "dictamen": "redactado_despacho",
    "contrato": "redactado_despacho",
    "escritura": "redactado_despacho",
    "burofax": "redactado_despacho",
    "consulta_administrativa": "recibido",
    "formulario": "recibido",
    "modelo_tributario": "recibido",
    "acta_societaria": "recibido",
    "libro_socios": "recibido",
    "cuentas_anuales": "recibido",
    "nomina": "recibido",
    "documento_identidad": "recibido",
    "factura": "recibido",
    "otro": None,
}


def inferir_origen_autoria(tipo_documento: str | None, nivel: int) -> str | None:
    """Nivel 2/3 es la biblioteca de plantillas del despacho -> siempre 'plantilla'.
    Nivel 1 (expedientes) se deriva del tipo de documento."""
    if nivel >= 2:
        return "plantilla"
    return ORIGEN_POR_TIPO.get(tipo_documento)


def categoria_relativa(path: Path, base: Path) -> str:
    """Categoria = primera subcarpeta bajo 'base' (ej. la raíz del cliente o
    del Nivel 2), no el padre inmediato -- así no se rompe con ficheros
    anidados varios niveles (ej. .../LIBRO DE ACTAS/2026/ACTA.pdf no debe dar
    categoria='2026')."""
    partes = path.relative_to(base).parts
    return partes[0] if len(partes) > 1 else "raiz"


def main() -> None:
    root = Path(os.environ["NIVEL2_ROOT"])
    nivel = int(os.environ.get("NIVEL_CONFIDENCIALIDAD", "2"))

    voyage_client = get_client()
    gemini_client = classify.get_client()
    conn = db.get_conn()
    cur = conn.cursor()

    total_ficheros = 0
    total_fragmentos = 0
    saltados = []

    ficheros = [p for p in root.rglob("*") if p.is_file()]
    ficheros_a_procesar, duplicados = elegir_sin_duplicados(ficheros)
    for p, motivo in duplicados:
        saltados.append((str(p), motivo))

    for path in ficheros_a_procesar:
        total_ficheros += 1
        resultado = extract_text(path)

        if resultado is None:
            saltados.append((str(path), "extension_no_soportada"))
            continue

        texto, formato_origen, advertencia = resultado

        if advertencia:
            saltados.append((str(path), advertencia))
            continue

        if not texto.strip():
            saltados.append((str(path), "sin_texto_extraible"))
            continue

        fragmentos = chunk_text(texto)
        if not fragmentos:
            continue

        embeddings = embed_batch(voyage_client, fragmentos, input_type="document")

        # La heurística de carpeta solo sabe de area_practica -- nunca de
        # tipo_documento, así que Gemini se llama siempre para completar lo
        # que falte. Le pasamos el área ya conocida como pista cuando existe,
        # para no hacerle adivinar dos veces lo que ya sabemos.
        area_heuristica = inferir_area_practica(path)
        area_clasificada, tipo_documento = classify.classify_document(
            gemini_client, texto, area_conocida=area_heuristica, nombre_fichero=path.name
        )
        area_practica = area_heuristica or area_clasificada

        metadata = {
            "nivel_confidencialidad": nivel,
            "cliente_id": None,  # Nivel 2/3: no aplica
            "categoria": categoria_relativa(path, root),
            "area_practica": area_practica,
            "tipo_documento": tipo_documento,
            "origen_autoria": inferir_origen_autoria(tipo_documento, nivel),
            "fecha": date.fromtimestamp(path.stat().st_mtime),
            "formato_origen": formato_origen,
            "ruta_original": str(path),
        }

        for i, (fragmento, embedding) in enumerate(zip(fragmentos, embeddings)):
            db.insert_chunk(cur, metadata, i, fragmento, embedding)
            total_fragmentos += 1

        conn.commit()
        print(f"[ok] {path.name} -> {len(fragmentos)} fragmentos")

    cur.execute("ANALYZE documentos;")  # importante para que el índice ivfflat funcione bien
    conn.commit()
    cur.close()
    conn.close()

    if saltados:
        with open("saltados.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["ruta", "motivo"])
            writer.writerows(saltados)

    print("\n--- Resumen ---")
    print(f"Ficheros vistos: {total_ficheros}")
    print(f"Fragmentos indexados: {total_fragmentos}")
    print(f"Ficheros saltados: {len(saltados)} (ver saltados.csv)")


if __name__ == "__main__":
    main()

"""Llamadas a la API de Voyage AI para generar embeddings.

input_type="document" al indexar, input_type="query" al buscar — Voyage
optimiza el vector distinto según el rol, mejora la calidad de recuperación.
"""

import os
import time

import voyageai
from voyageai.error import APIConnectionError, RateLimitError, ServiceUnavailableError

BATCH_SIZE = 128  # Voyage acepta lotes; evita una llamada por fragmento
MAX_REINTENTOS = 5
ESPERA_INICIAL_SEGUNDOS = 20  # con el límite gratuito (3 RPM) hay que esperar entre peticiones


def get_client() -> voyageai.Client:
    return voyageai.Client(api_key=os.environ["VOYAGE_API_KEY"])


def embed_batch(client: voyageai.Client, textos: list[str], input_type: str) -> list[list[float]]:
    modelo = os.environ.get("VOYAGE_MODEL", "voyage-3.5")
    embeddings: list[list[float]] = []

    for i in range(0, len(textos), BATCH_SIZE):
        lote = textos[i:i + BATCH_SIZE]
        embeddings.extend(_embed_lote_con_reintentos(client, lote, modelo, input_type))

    return embeddings


def _embed_lote_con_reintentos(client, lote, modelo, input_type) -> list[list[float]]:
    espera = ESPERA_INICIAL_SEGUNDOS
    for intento in range(1, MAX_REINTENTOS + 1):
        try:
            resultado = client.embed(lote, model=modelo, input_type=input_type)
            return resultado.embeddings
        except RateLimitError:
            if intento == MAX_REINTENTOS:
                raise
            print(f"  [limite de Voyage alcanzado, esperando {espera}s antes de reintentar ({intento}/{MAX_REINTENTOS})]")
            time.sleep(espera)
            espera *= 2  # backoff exponencial: 20s, 40s, 80s...
    raise RuntimeError("No se pudo obtener embeddings tras los reintentos")

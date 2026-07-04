"""Clasifica un documento en área de práctica y tipo de documento, como
respaldo cuando la heurística de palabras clave (en ingest.py) no encuentra
nada. Se usa una muestra del texto, no el documento completo.

Proveedor configurable por CLASSIFY_PROVIDER en .env: gemini / deepseek / ollama.
La firma pública (get_client / classify_document) no cambia entre proveedores,
así que ingest.py no necesita saber cuál está activo.
"""

import json
import os
import time

import requests

PROVEEDOR = os.environ.get("CLASSIFY_PROVIDER", "gemini").lower()
MAX_PALABRAS_MUESTRA = 600

AREAS_PRACTICA = [
    "fiscal", "laboral", "civil", "mercantil", "penal",
    "administrativo", "concursal", "procesal", "otro",
]
TIPOS_DOCUMENTO = [
    "contrato", "demanda", "contestacion", "recurso", "dictamen",
    "formulario", "consulta_administrativa", "escritura",
    "modelo_tributario", "acta_societaria", "libro_socios",
    "cuentas_anuales", "nomina", "burofax", "documento_identidad",
    "factura", "otro",
]

SYSTEM_PROMPT = f"""Eres un clasificador de documentos para un despacho de abogados generalista
que lleva tanto litigios como administración societaria/fiscal de empresas y particulares.
Se te da el nombre de fichero y un fragmento del documento; en este despacho el nombre de
fichero suele ser una pista muy fiable del tipo de documento (ej. "111 4T 2025.pdf" es un
modelo_tributario, "LIBRO DE SOCIOS.pdf" es libro_socios) --úsalo activamente.

area_practica debe ser exactamente uno de: {", ".join(AREAS_PRACTICA)}
tipo_documento debe ser exactamente uno de: {", ".join(TIPOS_DOCUMENTO)}

Responde ÚNICAMENTE con un objeto JSON, sin texto adicional, sin backticks:
{{"area_practica": "...", "tipo_documento": "..."}}"""


def get_client():
    if PROVEEDOR == "gemini":
        from google import genai
        return genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    if PROVEEDOR in ("deepseek", "ollama"):
        return None  # stateless: cada llamada usa requests directamente
    raise ValueError(f"CLASSIFY_PROVIDER desconocido: {PROVEEDOR!r} (usa gemini/deepseek/ollama)")


def _llamar_gemini(client, muestra: str, system_prompt: str) -> str | None:
    from google.genai import types
    from google.genai.errors import ServerError

    modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash-lite")
    respuesta = None
    for intento in range(3):
        try:
            respuesta = client.models.generate_content(
                model=modelo,
                contents=muestra,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    max_output_tokens=300,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                ),
            )
            break
        except ServerError:
            # 503 por alta demanda -- suele ser transitorio.
            if intento == 2:
                raise
            time.sleep(2**intento)
    return respuesta.text


def _llamar_deepseek(muestra: str, system_prompt: str) -> str | None:
    modelo = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    resp = requests.post(
        "https://api.deepseek.com/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"},
        json={
            "model": modelo,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": muestra},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 300,
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def _llamar_ollama(muestra: str, system_prompt: str) -> str | None:
    """Requiere Ollama corriendo en local (u OLLAMA_URL apuntando a otra
    máquina) con el modelo ya descargado (`ollama pull <modelo>`). Gratis,
    pero la calidad de clasificación depende del modelo local elegido."""
    base_url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
    modelo = os.environ.get("OLLAMA_MODEL", "llama3.1")
    resp = requests.post(
        f"{base_url}/api/chat",
        json={
            "model": modelo,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": muestra},
            ],
            "format": "json",
            "stream": False,
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def classify_document(
    client, texto: str, area_conocida: str | None = None, nombre_fichero: str | None = None
) -> tuple[str | None, str | None]:
    muestra_texto = " ".join(texto.split()[:MAX_PALABRAS_MUESTRA])
    if not muestra_texto.strip():
        return None, None

    muestra = f"Nombre de fichero: {nombre_fichero}\n\n{muestra_texto}" if nombre_fichero else muestra_texto

    system_prompt = SYSTEM_PROMPT
    if area_conocida:
        system_prompt += (
            f'\n\nYa se sabe que area_practica es "{area_conocida}" por la carpeta '
            "donde está el documento -- devuélvelo tal cual y concéntrate en acertar "
            "bien tipo_documento."
        )

    try:
        if PROVEEDOR == "gemini":
            texto_respuesta = _llamar_gemini(client, muestra, system_prompt)
        elif PROVEEDOR == "deepseek":
            texto_respuesta = _llamar_deepseek(muestra, system_prompt)
        elif PROVEEDOR == "ollama":
            texto_respuesta = _llamar_ollama(muestra, system_prompt)
        else:
            raise ValueError(f"CLASSIFY_PROVIDER desconocido: {PROVEEDOR!r}")

        if not texto_respuesta:
            print(f"  [aviso: {PROVEEDOR} devolvió respuesta vacía]")
            return None, None

        datos = json.loads(texto_respuesta.strip())
        area = datos.get("area_practica")
        tipo = datos.get("tipo_documento")
        area = area if area in AREAS_PRACTICA else None
        tipo = tipo if tipo in TIPOS_DOCUMENTO else None
        return area, tipo
    except Exception as e:
        print(f"  [aviso: no se pudo clasificar con {PROVEEDOR}: {e}]")
        return None, None

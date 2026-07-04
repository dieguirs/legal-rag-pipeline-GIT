"""Conexión a Postgres y operaciones sobre la tabla `documentos`."""

import os

import psycopg2
from pgvector.psycopg2 import register_vector


def get_conn():
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    register_vector(conn)
    return conn


def insert_chunk(cur, metadata: dict, chunk_index: int, contenido: str, embedding: list[float]) -> None:
    cur.execute(
        """
        INSERT INTO documentos
            (nivel_confidencialidad, cliente_id, expediente_id, categoria, area_practica,
             tipo_documento, origen_autoria, fecha, formato_origen, ruta_original,
             chunk_index, contenido, embedding)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
        """,
        (
            metadata["nivel_confidencialidad"],
            metadata.get("cliente_id"),
            metadata.get("expediente_id"),
            metadata.get("categoria"),
            metadata.get("area_practica"),
            metadata.get("tipo_documento"),
            metadata.get("origen_autoria"),
            metadata.get("fecha"),
            metadata["formato_origen"],
            metadata["ruta_original"],
            chunk_index,
            contenido,
            embedding,
        ),
    )


def upsert_cliente(cur, cliente_id: str, nombre: str) -> None:
    cur.execute(
        """
        INSERT INTO clientes (cliente_id, nombre)
        VALUES (%s, %s)
        ON CONFLICT (cliente_id) DO NOTHING
        """,
        (cliente_id, nombre),
    )


def get_or_create_expediente_general(cur, cliente_id: str) -> int:
    """Cada cliente tiene un expediente 'general' que recoge todo lo que no se
    haya podido separar por asunto durante la ingesta automática -- se puede
    dividir a mano en varios expedientes más adelante sin re-ingestar nada."""
    cur.execute(
        "SELECT expediente_id FROM expedientes WHERE cliente_id = %s AND asunto = 'General' LIMIT 1",
        (cliente_id,),
    )
    fila = cur.fetchone()
    if fila:
        return fila[0]

    cur.execute(
        "INSERT INTO expedientes (cliente_id, asunto) VALUES (%s, 'General') RETURNING expediente_id",
        (cliente_id,),
    )
    return cur.fetchone()[0]


def search(
    cur,
    embedding: list[float],
    nivel_confidencialidad: int | None,
    area_practica: str | None = None,
    cliente_id: str | None = None,
    top_k: int = 5,
):
    condiciones = []
    parametros = [embedding]

    if nivel_confidencialidad is not None:
        condiciones.append("nivel_confidencialidad = %s")
        parametros.append(nivel_confidencialidad)
    if area_practica is not None:
        condiciones.append("area_practica = %s")
        parametros.append(area_practica)
    if cliente_id is not None:
        condiciones.append("cliente_id = %s")
        parametros.append(cliente_id)

    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""

    cur.execute(
        f"""
        SELECT ruta_original, categoria, area_practica, tipo_documento, contenido,
               1 - (embedding <=> %s::vector) AS similitud
        FROM documentos
        {where}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        parametros + [embedding, top_k],
    )
    return cur.fetchall()


def buscar_modelos(
    cur,
    embedding: list[float],
    tipo_documento: str | None = None,
    area_practica: str | None = None,
    top_k: int = 5,
):
    """Busca en el 'banco de modelos': plantillas en blanco (Nivel 2) + escritos
    que redactó el despacho en expedientes reales (origen_autoria =
    'redactado_despacho'). NO filtra por cliente -- ese es el sentido, encontrar
    un precedente parecido venga del cliente que venga. Nunca devuelve documentos
    'recibido' (de terceros/administrativos), que no sirven de modelo.

    Devuelve también cliente_id y nivel para que el llamador pueda avisar de que
    un ejemplo real contiene datos de otro cliente y hay que anonimizarlo."""
    condiciones = ["origen_autoria IN ('plantilla', 'redactado_despacho')"]
    parametros = [embedding]

    if tipo_documento is not None:
        condiciones.append("tipo_documento = %s")
        parametros.append(tipo_documento)
    if area_practica is not None:
        condiciones.append("area_practica = %s")
        parametros.append(area_practica)

    where = " AND ".join(condiciones)

    cur.execute(
        f"""
        SELECT ruta_original, nivel_confidencialidad, cliente_id, area_practica,
               tipo_documento, origen_autoria, contenido,
               1 - (embedding <=> %s::vector) AS similitud
        FROM documentos
        WHERE {where}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        parametros + [embedding, top_k],
    )
    return cur.fetchall()


def buscar_jurisprudencia_cendoj(cur, embedding: list[float], top_k: int = 5):
    """Búsqueda semántica sobre el corpus local de CENDOJ (scraper.py + limpiar.py
    + cargar.py) -- NO es la base completa de CENDOJ, solo lo que se ha scrapeado
    y cargado a mano hasta ahora. Excluye filas sin embedding (pendientes de
    cargar.py)."""
    cur.execute(
        """
        SELECT ecli, roj, organo_bd, sala, fecha_resolucion, ponente, resumen, url_origen,
               1 - (embedding <=> %s::vector) AS similitud
        FROM jurisprudencia_cendoj
        WHERE embedding IS NOT NULL
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        [embedding, embedding, top_k],
    )
    return cur.fetchall()


def buscar_clientes_por_nombre(cur, texto: str, limite: int = 10) -> list[tuple[str, str]]:
    """Busca clientes cuyo nombre contenga el texto dado (insensible a mayúsculas
    y acentos no incluido -- coincide literalmente salvo mayúsculas). Es el paso
    obligatorio antes de poder buscar en el expediente de un cliente concreto:
    fuerza a resolver un cliente_id exacto en vez de dejar buscar "a ciegas"
    en todo Nivel 1."""
    cur.execute(
        "SELECT cliente_id, nombre FROM clientes WHERE nombre ILIKE %s ORDER BY nombre LIMIT %s",
        (f"%{texto}%", limite),
    )
    return cur.fetchall()

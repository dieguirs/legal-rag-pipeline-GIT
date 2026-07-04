"""Módulo B del diagrama de arquitectura: servidor MCP que expone el índice
local (Módulo A) como herramientas que Claude puede llamar directamente.

Sirve Nivel 2/3 (plantillas y biblioteca, `buscar_documentos`) y Nivel 1
(expedientes de cliente reales, ya con DPA/opt-out de Voyage confirmado).
El acceso a Nivel 1 está deliberadamente compartimentado: `buscar_expediente_cliente`
exige un `cliente_id` exacto, que solo se puede obtener llamando antes a
`buscar_cliente`. No existe ninguna herramienta que busque en Nivel 1 sin fijar
un cliente concreto -- así se evita mezclar u exponer datos entre clientes.

Uso local (stdio), para Claude Desktop o Claude Code:
    python mcp_server.py
Normalmente no se ejecuta a mano -- el cliente MCP (Claude Desktop/Code) lo
lanza él mismo según la configuración que se explica en README_MCP.md.
"""

import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

import db
from embeddings import embed_batch, get_client as get_voyage_client
from jurisprudencia import buscar_jurisprudencia, sumario_boe, verificar_norma_boe

load_dotenv()

mcp = FastMCP("indice-legal-local")

_voyage_client = None


def _voyage():
    global _voyage_client
    if _voyage_client is None:
        _voyage_client = get_voyage_client()
    return _voyage_client


@mcp.tool()
def buscar_documentos(pregunta: str, area_practica: str | None = None, top_k: int = 5) -> str:
    """Busca en el índice local de plantillas y documentos del despacho (Nivel 2/3:
    modelos, contratos-tipo, formularios, biblioteca -- nunca expedientes de cliente).

    Args:
        pregunta: la consulta en lenguaje natural sobre lo que se necesita.
        area_practica: filtra por área si se conoce -- uno de: fiscal, laboral,
            civil, mercantil, penal, administrativo, concursal, procesal. Si no
            se especifica, busca en todas las áreas.
        top_k: número de resultados a devolver (por defecto 5).
    """
    [embedding] = embed_batch(_voyage(), [pregunta], input_type="query")

    conn = db.get_conn()
    cur = conn.cursor()
    resultados = db.search(
        cur, embedding, nivel_confidencialidad=2, area_practica=area_practica, top_k=top_k
    )
    cur.close()
    conn.close()

    if not resultados:
        return "No se encontraron documentos relevantes en el índice local."

    bloques = []
    for ruta, categoria, area, tipo, contenido, similitud in resultados:
        bloques.append(
            f"[similitud {similitud:.2f}] {ruta}\n"
            f"área: {area or 'sin clasificar'} | tipo: {tipo or 'sin clasificar'}\n"
            f"{contenido[:500]}"
        )

    return "\n\n---\n\n".join(bloques)


@mcp.tool()
def buscar_modelo(pregunta: str, tipo_documento: str | None = None, area_practica: str | None = None, top_k: int = 5) -> str:
    """Busca en el BANCO DE MODELOS del despacho un precedente parecido que
    reutilizar en un caso nuevo: plantillas en blanco (biblioteca) y escritos
    que el despacho ya redactó en casos anteriores (demandas, contestaciones,
    recursos, contratos...). Busca en TODOS los clientes -- el objetivo es
    encontrar un buen modelo venga del expediente que venga.

    Úsala cuando el abogado pida "un modelo de...", "algo parecido a lo que
    hicimos en...", "cómo redactamos normalmente un...". No devuelve documentos
    recibidos de terceros ni administrativos (no sirven de plantilla).

    IMPORTANTE: los ejemplos que provienen de un expediente real contienen datos
    de otro cliente. Cuando presentes uno, indícalo y advierte de que hay que
    anonimizarlo antes de reutilizarlo, y de verificar que no hay conflicto de
    interés con el cliente de origen.

    Args:
        pregunta: qué modelo se busca, en lenguaje natural.
        tipo_documento: filtra por tipo si se conoce (demanda, contestacion,
            recurso, contrato, dictamen, escritura, burofax...).
        area_practica: filtra por área (civil, laboral, mercantil, fiscal...).
        top_k: número de resultados (por defecto 5).
    """
    [embedding] = embed_batch(_voyage(), [pregunta], input_type="query")

    conn = db.get_conn()
    cur = conn.cursor()
    resultados = db.buscar_modelos(cur, embedding, tipo_documento=tipo_documento, area_practica=area_practica, top_k=top_k)
    cur.close()
    conn.close()

    if not resultados:
        return "No se encontró ningún modelo relevante en el banco de plantillas ni en los escritos previos del despacho."

    bloques = []
    for ruta, nivel, cliente_id, area, tipo, origen, contenido, similitud in resultados:
        if origen == "plantilla":
            etiqueta = "PLANTILLA (biblioteca, sin datos de cliente)"
        else:
            etiqueta = f"EJEMPLO REAL del expediente de «{cliente_id}» — ANONIMIZAR antes de reutilizar y comprobar conflicto de interés"
        bloques.append(
            f"[similitud {similitud:.2f}] {etiqueta}\n"
            f"{ruta}\n"
            f"área: {area or 'sin clasificar'} | tipo: {tipo or 'sin clasificar'}\n"
            f"{contenido[:500]}"
        )

    return "\n\n---\n\n".join(bloques)


@mcp.tool()
def buscar_cliente(nombre_o_fragmento: str) -> str:
    """Busca clientes del despacho por nombre o razón social (coincidencia
    parcial). Es el paso obligatorio antes de poder consultar el expediente
    de un cliente: `buscar_expediente_cliente` necesita el cliente_id exacto
    que devuelve esta herramienta, no acepta nombres libres.

    Args:
        nombre_o_fragmento: nombre completo o parcial de la persona física o
            jurídica (ej. "Acha Ojeda" o "Acebo").
    """
    conn = db.get_conn()
    cur = conn.cursor()
    resultados = db.buscar_clientes_por_nombre(cur, nombre_o_fragmento)
    cur.close()
    conn.close()

    if not resultados:
        return f"No se encontró ningún cliente que coincida con {nombre_o_fragmento!r}."
    if len(resultados) > 1:
        listado = "\n".join(f"- {nombre}  (cliente_id: {cid})" for cid, nombre in resultados)
        return (
            f"Hay {len(resultados)} clientes que coinciden con {nombre_o_fragmento!r}. "
            f"Pide al usuario que confirme cuál antes de buscar en su expediente:\n{listado}"
        )

    cid, nombre = resultados[0]
    return f"Cliente encontrado: {nombre}  (cliente_id: {cid})"


@mcp.tool()
def buscar_expediente_cliente(
    cliente_id: str, pregunta: str, area_practica: str | None = None, top_k: int = 5
) -> str:
    """Busca en el expediente (Nivel 1, confidencial) de UN cliente concreto:
    procedimientos administrativos, fiscal, laboral, contratos, judiciales...
    de ese cliente y solo de ese cliente.

    IMPORTANTE: cliente_id tiene que ser el valor exacto devuelto por
    `buscar_cliente` -- nunca inventes ni adivines un cliente_id, y nunca
    llames a esta herramienta sin haber confirmado antes con el usuario de
    qué cliente se trata si `buscar_cliente` devolvió varias coincidencias.
    No mezcles en la misma respuesta resultados de dos clientes distintos.

    Args:
        cliente_id: identificador exacto del cliente (de buscar_cliente).
        pregunta: la consulta en lenguaje natural sobre el expediente.
        area_practica: filtra por área si se conoce -- uno de: fiscal, laboral,
            civil, mercantil, penal, administrativo, concursal, procesal. Si no
            se especifica, busca en todas las áreas del expediente.
        top_k: número de resultados a devolver (por defecto 5).
    """
    conn = db.get_conn()
    cur = conn.cursor()
    cur.execute("SELECT nombre FROM clientes WHERE cliente_id = %s", (cliente_id,))
    fila = cur.fetchone()
    if fila is None:
        cur.close()
        conn.close()
        return (
            f"cliente_id {cliente_id!r} no existe. Llama primero a buscar_cliente "
            "para obtener un cliente_id válido -- no lo inventes."
        )
    nombre_cliente = fila[0]

    [embedding] = embed_batch(_voyage(), [pregunta], input_type="query")
    resultados = db.search(
        cur,
        embedding,
        nivel_confidencialidad=1,
        area_practica=area_practica,
        cliente_id=cliente_id,
        top_k=top_k,
    )
    cur.close()
    conn.close()

    if not resultados:
        return f"No se encontraron documentos relevantes en el expediente de {nombre_cliente}."

    bloques = [f"Resultados del expediente de: {nombre_cliente} (cliente_id: {cliente_id})"]
    for ruta, categoria, area, tipo, contenido, similitud in resultados:
        bloques.append(
            f"[similitud {similitud:.2f}] {ruta}\n"
            f"categoría: {categoria or 'sin clasificar'} | área: {area or 'sin clasificar'} | "
            f"tipo: {tipo or 'sin clasificar'}\n"
            f"{contenido[:500]}"
        )

    return "\n\n---\n\n".join(bloques)


@mcp.tool()
def buscar_jurisprudencia_cendoj(pregunta: str, top_k: int = 5) -> str:
    """Busca jurisprudencia (sentencias) en un corpus LOCAL de CENDOJ, scrapeado
    y cargado a mano de antemano para temas concretos -- NO es una consulta en
    vivo a todo CENDOJ ni un servicio jurídico oficial (CENDOJ no tiene API
    pública). Solo encontrará algo si ya se scrapeó ese tema con scraper.py.

    Úsala cuando el abogado pida jurisprudencia/sentencias sobre un asunto o
    expediente concreto. SIEMPRE indica en la respuesta que esto es un corpus
    parcial y local, no una búsqueda exhaustiva ni oficial -- si no hay
    resultados relevantes, dilo explícitamente en vez de recurrir a memoria de
    entrenamiento sin advertirlo.

    Args:
        pregunta: la cuestión jurídica o los hechos, en lenguaje natural.
        top_k: número de sentencias a devolver (por defecto 5).
    """
    resultados = buscar_jurisprudencia(_voyage(), pregunta, top_k=top_k)

    if not resultados:
        return (
            "No se encontró jurisprudencia relevante en el corpus LOCAL de CENDOJ "
            "(que solo cubre temas ya scrapeados de antemano, no todo CENDOJ). "
            "No presentes esto como ausencia de jurisprudencia real sobre el tema."
        )

    bloques = [
        "AVISO: resultados de un corpus LOCAL y PARCIAL de CENDOJ (no es consulta "
        "en vivo ni servicio jurídico oficial) -- verificar antes de citar."
    ]
    for r in resultados:
        bloques.append(
            f"[similitud {r['similitud']:.2f}] {r['ecli']} ({r['roj'] or 'sin ROJ'})\n"
            f"órgano: {r['organo_bd'] or 'desconocido'} | sala: {r['sala'] or 'desconocida'} | "
            f"fecha: {r['fecha_resolucion'] or 'desconocida'} | ponente: {r['ponente'] or 'desconocido'}\n"
            f"{(r['resumen'] or '')[:500]}\n"
            f"origen: {r['url_origen'] or 'sin url'}"
        )

    return "\n\n---\n\n".join(bloques)


@mcp.tool()
def verificar_norma(identificador_boe: str) -> str:
    """Verifica contra el BOE oficial que una norma (ley, real decreto...)
    existe y consulta su estado de vigencia. Requiere el identificador BOE
    exacto (formato 'BOE-A-AAAA-NNNNN'); no permite búsqueda por texto libre
    ni verifica sentencias/jurisprudencia (eso no está disponible todavía).

    Args:
        identificador_boe: identificador oficial, ej. 'BOE-A-1889-4763'.
    """
    resultado = verificar_norma_boe(identificador_boe)
    if not resultado["existe"]:
        return f"No existe ningún documento en el BOE con el identificador {identificador_boe!r}. No lo cites como verificado."

    return (
        f"Verificado en BOE: {resultado['titulo']}\n"
        f"Identificador: {resultado['identificador']}\n"
        f"Fecha disposición: {resultado['fecha_disposicion']} | Publicación: {resultado['fecha_publicacion']}\n"
        f"Estado de vigencia: {resultado['estado_vigencia']}"
    )


@mcp.tool()
def sumario_boe_dia(fecha: str) -> str:
    """Lista las disposiciones publicadas en el BOE en una fecha concreta.

    Args:
        fecha: formato AAAAMMDD, ej. '20260701'.
    """
    resultado = sumario_boe(fecha)
    if not resultado["existe"]:
        return f"No hay BOE publicado el {fecha} (fin de semana/festivo, o fecha inválida)."

    lineas = [f"BOE del {fecha} -- {len(resultado['items'])} disposiciones:"]
    for it in resultado["items"]:
        lineas.append(f"- [{it['identificador']}] {it['titulo']}")
    return "\n".join(lineas)


if __name__ == "__main__":
    mcp.run()

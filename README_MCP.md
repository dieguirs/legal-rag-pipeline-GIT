# Conectar el índice local a Claude (Módulo B)

`mcp_server.py` expone tu índice como una herramienta que Claude puede llamar.
Para usarlo, tienes que decirle a Claude Desktop que lo lance.

## 1. Localiza el archivo de configuración de Claude Desktop

En Windows:
```
%APPDATA%\Claude\claude_desktop_config.json
```
(Pégalo en el explorador de archivos, o en PowerShell: `notepad $env:APPDATA\Claude\claude_desktop_config.json`)

Si no existe, créalo con este contenido mínimo.

## 2. Añade el servidor a la configuración

```json
{
  "mcpServers": {
    "indice-legal-local": {
      "command": "C:\\Users\\mariajesus.montoya\\Downloads\\claude voyage pipelina\\venv\\Scripts\\python.exe",
      "args": [
        "C:\\Users\\mariajesus.montoya\\Downloads\\claude voyage pipelina\\mcp_server.py"
      ]
    }
  }
}
```

Ajusta las rutas a las tuyas exactas (usa doble barra invertida `\\` en JSON).
Importante: apunta al `python.exe` de dentro de `venv\Scripts`, no a un Python
del sistema -- si no, no tendrá instaladas las dependencias del proyecto.

## 3. Reinicia Claude Desktop

Ciérralo del todo (no solo la ventana, también de la bandeja del sistema) y
vuelve a abrirlo. Si la conexión funciona, verás un icono de herramientas/
conectores en la esquina del chat indicando que `indice-legal-local` está
disponible.

## 4. Pruébalo

Pregúntale a Claude directamente en el chat, por ejemplo:

> Busca en el índice local un modelo de contrato de arrendamiento de garaje

Claude debería llamar a la herramienta `buscar_documentos` sola, sin que
tengas que decirle cómo, y devolverte los fragmentos más relevantes con su
ruta original.

## Herramientas disponibles

- **`buscar_documentos`**: Nivel 2/3 (plantillas y biblioteca, sin datos de cliente).
- **`buscar_cliente`**: busca un cliente por nombre/razón social. Paso obligatorio
  antes de consultar un expediente -- devuelve el `cliente_id` exacto, o la lista
  de coincidencias si el nombre es ambiguo.
- **`buscar_expediente_cliente`**: Nivel 1 (expediente confidencial de un cliente
  concreto). Exige el `cliente_id` exacto de `buscar_cliente` -- no acepta
  nombres libres ni permite buscar en todo Nivel 1 a la vez, así se evita que
  el agente mezcle o exponga datos entre clientes distintos.

## Qué NO hace todavía este servidor

- No verifica vigencia de lo que devuelve -- eso es el Módulo C, pendiente.
- No consulta `gestiones` (histórico de tareas realizadas/pendientes) -- esa
  tabla existe en el esquema pero todavía no la rellena ninguna ingesta.
- No escribe nada, solo lee -- no hay riesgo de que modifique el índice por accidente.
- No verifica jurisprudencia externa (CENDOJ/BOE/vLex/Aranzadi) -- eso también
  es Módulo C / conectores pendientes.

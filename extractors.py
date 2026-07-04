"""Extrae texto plano de los formatos que hay en el servidor: docx, pdf, html,
xls/xlsx.

Cada función devuelve (texto, formato_origen, advertencia_o_None).
Un PDF con muy poco texto por página se considera escaneado y se reintenta
con OCR (Tesseract) -- pero solo esas páginas, nunca un PDF con texto normal
que además tenga un logo/imagen, para no gastar OCR de más.
"""

import os
from pathlib import Path

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
import openpyxl
import pdfplumber
import pytesseract
import xlrd

MIN_CHARS_POR_PAGINA_PDF = 40  # umbral heurístico para detectar PDF escaneado (activa OCR)

os.environ["TESSDATA_PREFIX"] = str(Path(__file__).parent / "tessdata")
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def extract_docx(path: Path) -> tuple[str, str, str | None]:
    doc = DocxDocument(str(path))
    parrafos = [p.text for p in doc.paragraphs if p.text.strip()]
    return "\n".join(parrafos), "docx", None


def _ocr_pagina(pagina) -> str:
    imagen = pagina.to_image(resolution=200).original
    return pytesseract.image_to_string(imagen, lang="spa")


def extract_pdf(path: Path) -> tuple[str, str, str | None]:
    textos = []
    paginas_con_ocr = 0
    with pdfplumber.open(str(path)) as pdf:
        num_paginas = len(pdf.pages)
        for pagina in pdf.pages:
            texto_pagina = pagina.extract_text() or ""
            # Solo se hace OCR de la página si el texto nativo es escaso --
            # una página con texto normal y además un logo/imagen ya tiene de
            # sobra texto nativo y no dispara OCR.
            if len(texto_pagina) < MIN_CHARS_POR_PAGINA_PDF:
                texto_ocr = _ocr_pagina(pagina)
                if len(texto_ocr) > len(texto_pagina):
                    texto_pagina = texto_ocr
                    paginas_con_ocr += 1
            textos.append(texto_pagina)
    texto = "\n".join(textos)

    if num_paginas > 0 and len(texto) / num_paginas < MIN_CHARS_POR_PAGINA_PDF:
        return texto, "pdf_escaneado", "poco texto incluso tras OCR, revisar a mano"

    formato_origen = "pdf_ocr" if paginas_con_ocr > 0 else "pdf_nativo"
    return texto, formato_origen, None


def extract_html(path: Path) -> tuple[str, str, str | None]:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        soup = BeautifulSoup(f.read(), "html.parser")
    return soup.get_text(separator="\n"), "html", None


def _fila_a_texto(valores) -> str:
    return " ".join(str(v) for v in valores if v not in (None, ""))


def extract_xls(path: Path) -> tuple[str, str, str | None]:
    """Formato Excel antiguo (.xls, binario) -- libros de actas y contables
    de despachos suelen venir en este formato en carpetas históricas."""
    libro = xlrd.open_workbook(str(path))
    lineas = []
    for hoja in libro.sheets():
        for fila in range(hoja.nrows):
            texto_fila = _fila_a_texto(hoja.row_values(fila))
            if texto_fila.strip():
                lineas.append(texto_fila)
    return "\n".join(lineas), "xls", None


def extract_xlsx(path: Path) -> tuple[str, str, str | None]:
    libro = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    lineas = []
    for hoja in libro.worksheets:
        for fila in hoja.iter_rows(values_only=True):
            texto_fila = _fila_a_texto(fila)
            if texto_fila.strip():
                lineas.append(texto_fila)
    return "\n".join(lineas), "xlsx", None


EXTRACTORES = {
    ".docx": extract_docx,
    ".pdf": extract_pdf,
    ".html": extract_html,
    ".htm": extract_html,
    ".xls": extract_xls,
    ".xlsx": extract_xlsx,
}


def extract_text(path: Path) -> tuple[str, str, str | None] | None:
    """Devuelve None si la extensión no está soportada todavía."""
    extractor = EXTRACTORES.get(path.suffix.lower())
    if extractor is None:
        return None
    try:
        return extractor(path)
    except Exception as e:
        # PDFs con contraseña, ficheros corruptos o truncados no deben tirar
        # abajo una ingesta de miles de documentos -- se registran como
        # saltados para revisarlos aparte, igual que un PDF escaneado.
        return "", path.suffix.lstrip("."), f"error_extraccion: {type(e).__name__}: {e}"

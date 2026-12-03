"""Reglas de los documentos legales que carga una empresa (HU-12) y que revisa el
administrador de la plataforma para aprobarla (HU-13).

Reglas:
- Se aceptan archivos PDF, JPG o PNG de máximo 5 MB cada uno. El tipo declarado por el
  cliente no basta: también se revisan los primeros bytes del archivo.
- RN-08: una empresa no se aprueba sin RUT, cámara de comercio y permiso sanitario.
"""

from dataclasses import dataclass
from enum import Enum

from app.domain.errores import DatosInvalidos
from app.domain.imagen import TAMANO_MAXIMO_BYTES

TIPOS_PERMITIDOS = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}
MENSAJE_FORMATO_DOCUMENTO = "Formato de archivo no permitido. Use PDF, JPG o PNG"
MENSAJE_TAMANO_DOCUMENTO = "El archivo supera el tamaño máximo de 5 MB"
MENSAJE_SIN_DOCUMENTOS = "Debe enviar al menos un documento"
MENSAJE_DOCUMENTOS_INCOMPLETOS = "La empresa no tiene cargados todos los documentos legales"

_FIRMAS = {
    "application/pdf": b"%PDF-",
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
}


class TipoDocumento(str, Enum):
    RUT = "rut"
    CAMARA_COMERCIO = "camara_comercio"
    PERMISO_SANITARIO = "permiso_sanitario"


@dataclass(frozen=True)
class ArchivoDocumento:
    """Documento recibido en la petición, ya leído en memoria.

    La capa API lo construye a partir del archivo subido para que el resto de capas no
    dependa de FastAPI. Tiene los mismos atributos que usa el almacenamiento (API-E05).
    """

    nombre: str
    tipo_contenido: str
    contenido: bytes

    @property
    def extension(self) -> str:
        return TIPOS_PERMITIDOS[self.tipo_contenido]


def validar_documento(archivo: ArchivoDocumento, tipo: TipoDocumento, empresa_id: int) -> None:
    """Valida formato y tamaño de un documento antes de subirlo."""
    data = {"empresa_id": empresa_id, "tipo": tipo.value}
    if not archivo.contenido:
        raise DatosInvalidos("El archivo está vacío", data)
    if len(archivo.contenido) > TAMANO_MAXIMO_BYTES:
        raise DatosInvalidos(MENSAJE_TAMANO_DOCUMENTO, data)
    firma = _FIRMAS.get(archivo.tipo_contenido)
    if firma is None or not archivo.contenido.startswith(firma):
        raise DatosInvalidos(MENSAJE_FORMATO_DOCUMENTO, {**data, "tipo_archivo": archivo.tipo_contenido})


def documentos_faltantes(documentos: dict) -> list[str]:
    """RN-08: tipos de documento que todavía no tienen un archivo cargado."""
    return [
        tipo.value
        for tipo in TipoDocumento
        if not (documentos.get(tipo.value) or {}).get("url")
    ]

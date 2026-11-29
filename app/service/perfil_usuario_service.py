"""Servicio del perfil de usuario (HU-04 · PRO-04): editar teléfono, ciudad y foto.

Flujo de `actualizar_perfil`:
1. La cuenta debe existir; el correo no se puede cambiar desde aquí (400 si llega otro).
2. Se exige al menos un dato o la foto. La foto se valida (JPG, PNG o WEBP, máximo 5 MB)
   antes de subirla al almacenamiento (API-E05).
3. Se guardan los cambios, se borra la foto anterior y se devuelve el perfil actualizado.

La validación de que el token sea del mismo usuario (403) queda pendiente hasta que las
rutas validen el JWT.
"""

import logging

from app.domain.errores import (
    DatosInvalidos,
    ErrorDominio,
    RecursoNoEncontrado,
    ServicioExternoNoDisponible,
)
from app.domain.imagen import ArchivoImagen, validar_imagenes
from app.domain.usuario import PerfilResponse, PerfilUpdate
from app.repository.usuario_repository import UsuarioRepository
from app.service.almacenamiento_service import AlmacenamientoCloudinary, AlmacenamientoLocal

logger = logging.getLogger(__name__)

SUBCARPETA_PERFILES = "perfiles"


class PerfilUsuarioService:
    def __init__(
        self,
        repositorio: UsuarioRepository,
        almacenamiento: AlmacenamientoCloudinary | AlmacenamientoLocal | None,
    ) -> None:
        self._repositorio = repositorio
        self._almacenamiento = almacenamiento

    def actualizar_perfil(
        self, usuario_id: int, datos: PerfilUpdate, foto: ArchivoImagen | None
    ) -> PerfilResponse:
        usuario = self._repositorio.obtener_por_id(usuario_id)
        if usuario is None:
            raise RecursoNoEncontrado("El usuario no existe", {"usuario_id": usuario_id})
        if datos.correo is not None and datos.correo != usuario["correo"]:
            raise DatosInvalidos(
                "El correo no se puede modificar desde el perfil", {"usuario_id": usuario_id}
            )

        cambios = datos.model_dump(exclude_none=True, exclude={"correo"})
        if not cambios and foto is None:
            raise DatosInvalidos(
                "Debe enviar al menos un dato o una foto para actualizar", {"usuario_id": usuario_id}
            )

        foto_anterior = None
        if foto is not None:
            validar_imagenes([foto], obligatorio=True, recurso="perfil")
            if self._almacenamiento is None:
                raise ServicioExternoNoDisponible(
                    "El almacenamiento de imágenes no está disponible", {"usuario_id": usuario_id}
                )
            guardada = self._almacenamiento.guardar(foto, f"{SUBCARPETA_PERFILES}/{usuario_id}")
            cambios["foto"] = vars(guardada)
            foto_anterior = usuario.get("foto")

        actualizado = self._repositorio.actualizar(usuario_id, cambios)
        if foto_anterior:
            self._borrar_foto_sin_fallar(foto_anterior)
        return self._a_perfil(actualizado)

    def _borrar_foto_sin_fallar(self, foto: dict) -> None:
        """Borra la foto reemplazada. Si falla, solo se registra: el perfil ya quedó guardado."""
        try:
            self._almacenamiento.eliminar(foto["identificador"])
        except ErrorDominio:
            logger.warning("No se pudo borrar la foto anterior %s", foto["identificador"])

    @staticmethod
    def _a_perfil(usuario: dict) -> PerfilResponse:
        foto = usuario.get("foto")
        return PerfilResponse(
            usuario_id=usuario["usuario_id"],
            nombre=usuario["nombre"],
            telefono=usuario["telefono"],
            ciudad=usuario.get("ciudad"),
            foto_url=foto["url"] if foto else None,
        )

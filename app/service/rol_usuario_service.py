"""Servicio de roles de usuario (HU-06 · PRO-06): asignar o modificar el rol de una cuenta.

Flujo de `cambiar_rol`:
1. Quien hace el cambio (`modificado_por`) debe ser un administrador de la plataforma con la
   cuenta activa; si no, 403. Mientras las rutas no validen el JWT, llega en el body.
2. La cuenta a modificar debe existir, no puede ser la del mismo administrador y no puede
   tener ya ese rol (409).
3. Se guarda el rol nuevo y el cambio queda en la bitácora de auditoría de la cuenta
   (`historial_rol`) con quién lo hizo y cuándo.

`sembrar_administrador_plataforma` crea el administrador de pruebas con id 1, porque el
registro (HU-01) solo crea cuentas con rol «usuario».
"""

from datetime import datetime, timezone
from typing import Callable

from app.domain.errores import ConflictoEstado, OperacionNoPermitida, RecursoNoEncontrado
from app.domain.usuario import (
    ID_ADMINISTRADOR_PLATAFORMA,
    MENSAJE_SIN_PERMISOS,
    CambioRol,
    EstadoCuenta,
    Rol,
    RolResponse,
)
from app.repository.usuario_repository import UsuarioRepository
from app.service import seguridad_service


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


class RolUsuarioService:
    def __init__(
        self,
        repositorio: UsuarioRepository,
        reloj: Callable[[], datetime] = _ahora_utc,
    ) -> None:
        self._repositorio = repositorio
        self._reloj = reloj

    def cambiar_rol(self, usuario_id: int, datos: CambioRol) -> RolResponse:
        administrador = self._repositorio.obtener_por_id(datos.modificado_por)
        if (
            administrador is None
            or administrador["rol"] != Rol.ADMINISTRADOR_PLATAFORMA
            or administrador["estado"] != EstadoCuenta.ACTIVE
        ):
            raise OperacionNoPermitida(MENSAJE_SIN_PERMISOS, {"usuario_id": usuario_id})

        usuario = self._repositorio.obtener_por_id(usuario_id)
        if usuario is None:
            raise RecursoNoEncontrado("El usuario no existe", {"usuario_id": usuario_id})
        if usuario_id == datos.modificado_por:
            raise ConflictoEstado("No puede cambiar su propio rol", {"usuario_id": usuario_id})

        rol_anterior = usuario["rol"]
        if rol_anterior == datos.rol:
            raise ConflictoEstado(
                f"El usuario ya tiene el rol {datos.rol.value}",
                {"usuario_id": usuario_id, "rol": datos.rol.value},
            )

        self._repositorio.actualizar(
            usuario_id,
            {
                "rol": datos.rol,
                "historial_rol": [
                    *usuario.get("historial_rol", []),
                    {
                        "rol_anterior": rol_anterior.value,
                        "rol_nuevo": datos.rol.value,
                        "modificado_por": datos.modificado_por,
                        "fecha": self._reloj(),
                    },
                ],
            },
        )
        return RolResponse(
            usuario_id=usuario_id,
            rol_anterior=rol_anterior,
            rol_nuevo=datos.rol,
            modificado_por=datos.modificado_por,
        )

    def sembrar_administrador_plataforma(self, correo: str, contrasena: str) -> None:
        """Crea el administrador de pruebas con id 1 si todavía no existe."""
        self._repositorio.sembrar(
            {
                "usuario_id": ID_ADMINISTRADOR_PLATAFORMA,
                "nombre": "Administrador Estetika Elora",
                "correo": correo,
                "telefono": "3000000000",
                "ciudad": None,
                "foto": None,
                "contrasena_hash": seguridad_service.hashear_contrasena(contrasena),
                "rol": Rol.ADMINISTRADOR_PLATAFORMA,
                "estado": EstadoCuenta.ACTIVE,
                "intentos_fallidos": 0,
                "bloqueado_hasta": None,
                "fecha_registro": self._reloj(),
            }
        )

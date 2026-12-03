"""Servicio del estado de las cuentas (HU-07 · PRO-07): suspender o reactivar una cuenta.

Flujo de `cambiar_estado`:
1. La cuenta debe existir. Al suspender, el motivo es obligatorio (RN-04).
2. Solo una cuenta ACTIVE se suspende y solo una SUSPENDED se reactiva (409 en otro caso).
3. Se guarda el estado nuevo y el cambio queda en la bitácora de la cuenta
   (`historial_estado`). Al suspender se marca `sesiones_invalidadas_en`: los tokens
   emitidos antes dejan de valer (401), aunque la cuenta se reactive después
   (AutorizacionService).
4. Se avisa al titular por correo (API-E03). Si el correo falla, el cambio se mantiene y la
   respuesta trae `notificado = false`.

Con la cuenta suspendida, el login (HU-02) la rechaza y toda ruta protegida responde 403, así
que no puede reservar (HU-37) ni reseñar (HU-46). Solo un administrador de la plataforma llega
a este servicio: la ruta exige su token.
"""

from datetime import datetime, timezone
from typing import Callable, Protocol

from app.domain.errores import (
    ConflictoEstado,
    DatosInvalidos,
    RecursoNoEncontrado,
    ServicioExternoNoDisponible,
)
from app.domain.usuario import (
    MENSAJE_MOTIVO_OBLIGATORIO,
    CambioEstadoCuenta,
    EstadoCuenta,
    EstadoCuentaResponse,
    estado_destino,
    estado_requerido,
    motivo_obligatorio,
)
from app.repository.usuario_repository import UsuarioRepository
from app.service.correo_service import Correo
from app.service.plantillas_correo import correo_cambio_estado_cuenta


class ServicioCorreo(Protocol):
    def enviar(self, correo: Correo) -> None: ...


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


class EstadoCuentaService:
    def __init__(
        self,
        repositorio: UsuarioRepository,
        correo: ServicioCorreo,
        reloj: Callable[[], datetime] = _ahora_utc,
    ) -> None:
        self._repositorio = repositorio
        self._correo = correo
        self._reloj = reloj

    def cambiar_estado(self, usuario_id: int, datos: CambioEstadoCuenta) -> EstadoCuentaResponse:
        usuario = self._repositorio.obtener_por_id(usuario_id)
        if usuario is None:
            raise RecursoNoEncontrado("El usuario no existe", {"usuario_id": usuario_id})
        if motivo_obligatorio(datos.accion, datos.motivo):
            raise DatosInvalidos(MENSAJE_MOTIVO_OBLIGATORIO, {"usuario_id": usuario_id})

        requerido = estado_requerido(datos.accion)
        if usuario["estado"] != requerido:
            raise ConflictoEstado(
                self._mensaje_conflicto(usuario["estado"], requerido),
                {"usuario_id": usuario_id, "estado": usuario["estado"].value},
            )

        nuevo_estado = estado_destino(datos.accion)
        ahora = self._reloj()
        cambios = {
            "estado": nuevo_estado,
            "motivo_suspension": datos.motivo if nuevo_estado == EstadoCuenta.SUSPENDED else None,
            "historial_estado": [
                *usuario.get("historial_estado", []),
                {
                    "accion": datos.accion.value,
                    "estado_anterior": usuario["estado"].value,
                    "estado_nuevo": nuevo_estado.value,
                    "motivo": datos.motivo,
                    "fecha": ahora,
                },
            ],
        }
        if nuevo_estado == EstadoCuenta.SUSPENDED:
            cambios["sesiones_invalidadas_en"] = ahora
        self._repositorio.actualizar(usuario_id, cambios)

        return EstadoCuentaResponse(
            usuario_id=usuario_id,
            estado=nuevo_estado,
            motivo=datos.motivo,
            notificado=self._notificar(usuario, nuevo_estado, datos.motivo),
        )

    def _notificar(self, usuario: dict, estado: EstadoCuenta, motivo: str | None) -> bool:
        suspendida = estado == EstadoCuenta.SUSPENDED
        correo = correo_cambio_estado_cuenta(
            usuario["correo"], usuario["nombre"], suspendida, motivo if suspendida else None
        )
        try:
            self._correo.enviar(correo)
        except ServicioExternoNoDisponible:
            return False
        return True

    @staticmethod
    def _mensaje_conflicto(actual: EstadoCuenta, requerido: EstadoCuenta) -> str:
        if actual == EstadoCuenta.PENDING_VERIFICATION:
            return "La cuenta aún no ha sido activada por su titular"
        if requerido == EstadoCuenta.ACTIVE:
            return "La cuenta ya se encuentra suspendida"
        return "La cuenta ya se encuentra activa"

"""Endpoints de servicios del catálogo (HU-25). Solo llaman al servicio y convierten errores en HTTP.

Aquí se conecta el servicio de servicios con Reservas, para saber si un servicio tiene
reservas futuras antes de desactivarlo (API-I18), y con Sedes, para regenerar los horarios
de sus sedes al activarlo (API-I19).
"""

from fastapi import APIRouter

from app.api.reserva_router import servicio as reservas
from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import servicio as sedes
from app.domain.errores import ErrorDominio
from app.domain.servicio import MENSAJE_SERVICIO_CON_RESERVAS, ServicioEstadoResponse, ServicioEstadoUpdate
from app.repository.empresa_repository import empresa_repository
from app.repository.servicio_repository import servicio_repository
from app.service.empresa_service import EmpresaService
from app.service.servicio_service import ServicioService

router = APIRouter(prefix="/api/v1")

servicio = ServicioService(servicio_repository, EmpresaService(empresa_repository))
servicio.registrar_contador_reservas(reservas.contar_futuras_servicio)
servicio.registrar_regenerador_sede(sedes.regenerar_disponibilidad)


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


@router.patch(
    "/servicios/{servicio_id}/estado",
    tags=["Servicios (HU-25)"],
    response_model=RespuestaApi[ServicioEstadoResponse],
    responses={
        400: _error("El estado no es ACTIVE ni INACTIVE", "El campo estado no es válido", {"estado": "BORRADO"}),
        403: _error(
            "La empresa del servicio no está aprobada (RN-07)",
            "La empresa no está aprobada para publicar en la plataforma",
            {"empresa_id": 19, "estado": "PENDING_APPROVAL"},
        ),
        404: _error("El servicio no existe", "El servicio no existe", {"servicio_id": 99}),
        409: _error(
            "El servicio tiene reservas futuras confirmadas (API-I18) o ya está en ese estado",
            MENSAJE_SERVICIO_CON_RESERVAS,
            {"servicio_id": 9, "reservas_futuras": 4},
        ),
        503: _error(
            "No hay conexión con la base de datos",
            "El servicio no está disponible en este momento. Intente más tarde",
            {},
        ),
    },
    summary="Activar o desactivar un servicio",
    description=(
        "INACTIVE retira el servicio del catálogo sin eliminarlo: deja de aparecer en la "
        "búsqueda y no se puede reservar, pero se conservan sus reservas pasadas y sus reseñas. "
        "No se permite desactivarlo si tiene reservas futuras confirmadas (API-I18). ACTIVE lo "
        "vuelve a publicar y regenera los horarios disponibles de sus sedes (API-I19). Solo "
        "empresas aprobadas (RN-07)."
    ),
)
def cambiar_estado_servicio(servicio_id: int, datos: ServicioEstadoUpdate):
    try:
        resultado = servicio.cambiar_estado(servicio_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Estado del servicio actualizado", data=resultado)

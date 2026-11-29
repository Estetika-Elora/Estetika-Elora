"""Endpoints de reseñas (HU-46). Solo llaman al servicio y convierten errores en HTTP.

Aquí se conecta el servicio de reseñas con el de sedes (API-I16), para que el detalle de la
sede (HU-29) y el perfil público de la empresa (HU-15) muestren las reseñas y el promedio.
"""

from fastapi import APIRouter, status

from app.api.reserva_router import servicio as reservas
from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import servicio as sedes
from app.api.usuario_router import servicio as usuarios
from app.domain.errores import ErrorDominio
from app.domain.resena import MENSAJE_CALIFICACION, MENSAJE_RESENA_DUPLICADA, ResenaCreate, ResenaResponse
from app.repository.resena_repository import resena_repository
from app.service.resena_service import ResenaService

router = APIRouter(prefix="/api/v1")

servicio = ResenaService(resena_repository, reservas, usuarios)
sedes.registrar_proveedor_resenas(servicio.listar_de_sede)


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


@router.post(
    "/resenas",
    tags=["Reseñas (HU-46)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[ResenaResponse],
    responses={
        400: _error(
            "La calificación no es un entero de 1 a 5 (RN-32) o el comentario supera 500 caracteres",
            MENSAJE_CALIFICACION,
            {"calificacion": 6},
        ),
        403: _error(
            "La reserva no es del usuario (RN-31) o su cuenta está suspendida (RN-04)",
            "Solo puede reseñar sus propias reservas",
            {"reserva_id": 1050},
        ),
        404: _error("La reserva o el usuario no existe", "La reserva no existe", {"reserva_id": 1050}),
        409: _error(
            "La reserva ya tiene una reseña (RN-33)",
            MENSAJE_RESENA_DUPLICADA,
            {"reserva_id": 1050},
        ),
        422: _error(
            "La reserva no está COMPLETED (RN-31)",
            "Solo se puede reseñar una reserva completada",
            {"reserva_id": 1051, "estado": "CONFIRMED"},
        ),
    },
    summary="Calificar y comentar un servicio ya recibido",
    description=(
        "Registra la reseña de una reserva COMPLETED del propio usuario (RN-31), consultando la "
        "reserva por la API-I10. La calificación es un entero de 1 a 5 (RN-32) y el comentario es "
        "opcional, de máximo 500 caracteres. Solo hay una reseña por reserva (RN-33) y una cuenta "
        "suspendida no puede reseñar (RN-04). Se responde con el promedio de la sede recalculado "
        "con las reseñas visibles (RN-35). El usuario_id llega en el body mientras las rutas no "
        "validen el token."
    ),
)
def registrar_resena(datos: ResenaCreate):
    try:
        resena = servicio.registrar(datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Reseña registrada correctamente", data=resena)

"""Endpoints de reseñas (HU-46, HU-47, HU-49 y HU-50). Solo llaman al servicio y convierten
errores en HTTP.

Aquí se conecta el servicio de reseñas con el de sedes (API-I16), para que el detalle de la
sede (HU-29) y el perfil público de la empresa (HU-15) muestren las reseñas y el promedio.

Consultar las reseñas y la calificación de una sede es público. Reseñar exige el token de una
cuenta con rol «usuario»; responder, el del administrador de la empresa dueña de la sede.
"""

from fastapi import APIRouter, Depends, Query, status

from app.api.autenticacion import ERROR_401, autorizacion, solo_administrador_empresa, solo_usuario
from app.api.reserva_router import servicio as reservas
from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import servicio as sedes
from app.api.usuario_router import servicio as usuarios
from app.domain.errores import ErrorDominio
from app.domain.resena import (
    MENSAJE_CALIFICACION,
    MENSAJE_CALIFICACION_SEDE,
    MENSAJE_RESENA_CON_RESPUESTA,
    MENSAJE_RESENA_OTRA_EMPRESA,
    MENSAJE_SEDE_SIN_RESENAS,
    MENSAJE_RESENA_DUPLICADA,
    MENSAJE_RESENAS_SEDE,
    MENSAJE_SIN_RESENAS,
    CalificacionSedeResponse,
    MENSAJE_ORDEN_INVALIDO,
    ResenaCreate,
    ResenaResponse,
    ResenasSedeResponse,
    RespuestaCreate,
    leer_orden,
    RespuestaResponse,
)
from app.repository.resena_repository import resena_repository
from app.service.resena_service import ResenaService

router = APIRouter(prefix="/api/v1")

servicio = ResenaService(resena_repository, reservas, usuarios, sedes)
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
        401: ERROR_401,
        403: _error(
            "La reserva no es del usuario del token (RN-31), su cuenta está suspendida (RN-04) "
            "o no tiene rol «usuario»",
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
        "con las reseñas visibles (RN-35). El usuario que reseña es el del token."
    ),
)
def registrar_resena(datos: ResenaCreate, usuario: dict = Depends(solo_usuario)):
    try:
        resena = servicio.registrar(datos, usuario["usuario_id"])
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Reseña registrada correctamente", data=resena)


@router.get(
    "/sedes/{sede_id}/resenas",
    tags=["Reseñas (HU-50)"],
    response_model=RespuestaApi[ResenasSedeResponse],
    responses={
        200: {
            "description": (
                "Reseñas visibles de la sede en la página pedida. Si no hay reseñas en esa página "
                "también responde 200, pero con success = false y la lista vacía"
            ),
        },
        400: _error(
            "El orden no es recientes ni calificacion, o la página es menor que 1",
            MENSAJE_ORDEN_INVALIDO,
            {"orden": "precio"},
        ),
        404: _error("La sede no existe o está inactiva", "La sede no existe o no está activa", {"sede_id": 45}),
        503: _error(
            "No hay conexión con la base de datos",
            "El servicio no está disponible en este momento. Intente más tarde",
            {},
        ),
    },
    summary="Consultar las reseñas de una sede",
    description=(
        "Lista pública, sin sesión iniciada, de las reseñas visibles de una sede activa con la "
        "respuesta de la sede (RN-34); las ocultas por moderación no aparecen. Se ordenan por "
        "más recientes (orden=recientes) o por mejor calificadas (orden=calificacion) y se "
        "entregan 10 por página. Si la reseña no tiene respuesta (HU-47), el campo respuesta "
        "sale en null."
    ),
)
def consultar_resenas_sede(
    sede_id: int,
    orden: str = Query("recientes", description="recientes o calificacion", examples=["recientes"]),
    pagina: int = Query(1, ge=1, description="Número de página, desde 1", examples=[1]),
):
    try:
        resultado = servicio.listar_publicas(sede_id, leer_orden(orden), pagina)
    except ErrorDominio as error:
        raise a_http(error) from error
    if not resultado.resenas:
        return RespuestaApi(message=MENSAJE_SIN_RESENAS, data=resultado, success=False)
    return RespuestaApi(message=MENSAJE_RESENAS_SEDE, data=resultado)


ERROR_SIN_CONEXION = _error(
    "No hay conexión con la base de datos",
    "El servicio no está disponible en este momento. Intente más tarde",
    {},
)


@router.post(
    "/resenas/{resena_id}/respuesta",
    tags=["Reseñas (HU-47)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[RespuestaResponse],
    responses={
        400: _error(
            "La respuesta está vacía o supera 500 caracteres",
            "El campo respuesta no puede superar 500 caracteres",
            {"respuesta": None},
        ),
        401: ERROR_401,
        403: _error(
            "La reseña es de una sede de otra empresa, o la cuenta no es administrador de empresa "
            "o está suspendida",
            MENSAJE_RESENA_OTRA_EMPRESA,
            {"resena_id": 415},
        ),
        404: _error("La reseña no existe", "La reseña no existe", {"resena_id": 999}),
        409: _error("La reseña ya tiene una respuesta (RN-33)", MENSAJE_RESENA_CON_RESPUESTA, {"resena_id": 415}),
        503: ERROR_SIN_CONEXION,
    },
    summary="Responder públicamente una reseña",
    description=(
        "La empresa dueña de la sede publica una respuesta a la reseña, de máximo 500 caracteres. "
        "Cada reseña admite una sola respuesta (RN-33). La respuesta aparece junto a la reseña "
        "en GET /sedes/{sede_id}/resenas (HU-50). Exige el token del administrador de la "
        "empresa dueña de la sede."
    ),
)
def responder_resena(
    resena_id: int, datos: RespuestaCreate, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        resultado = servicio.responder(resena_id, datos, autorizacion.empresas_del_usuario(usuario))
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Respuesta publicada correctamente", data=resultado)


@router.get(
    "/sedes/{sede_id}/calificacion",
    tags=["Reseñas (HU-49)"],
    response_model=RespuestaApi[CalificacionSedeResponse],
    responses={
        200: {
            "description": (
                "Calificación guardada de la sede. Si todavía no tiene reseñas visibles también "
                "responde 200, con success = false, promedio 0 y total 0"
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "con_resenas": {
                            "summary": "La sede tiene reseñas",
                            "value": {
                                "message": MENSAJE_CALIFICACION_SEDE,
                                "data": {"sede_id": 41, "calificacion_promedio": 4.6, "total_resenas": 28},
                                "success": True,
                            },
                        },
                        "sin_resenas": {
                            "summary": "La sede no tiene reseñas",
                            "value": {
                                "message": MENSAJE_SEDE_SIN_RESENAS,
                                "data": {"sede_id": 45, "calificacion_promedio": 0, "total_resenas": 0},
                                "success": False,
                            },
                        },
                    }
                }
            },
        },
        404: _error("La sede no existe", "La sede no existe", {"sede_id": 99}),
        503: ERROR_SIN_CONEXION,
    },
    summary="Consultar la calificación promedio de una sede",
    description=(
        "Devuelve el promedio (con un decimal) y el total de reseñas visibles de la sede (RN-35). "
        "El valor se recalcula y se guarda en la sede cada vez que se registra una reseña "
        "(HU-46); este endpoint solo lee lo guardado. Las reseñas ocultas por moderación no "
        "cuentan."
    ),
)
def consultar_calificacion_sede(sede_id: int):
    try:
        resultado = servicio.consultar_calificacion(sede_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    if resultado.total_resenas == 0:
        return RespuestaApi(message=MENSAJE_SEDE_SIN_RESENAS, data=resultado, success=False)
    return RespuestaApi(message=MENSAJE_CALIFICACION_SEDE, data=resultado)

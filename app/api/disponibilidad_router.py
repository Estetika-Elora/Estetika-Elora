"""Endpoints de la agenda de la sede: generar los horarios disponibles de un servicio (HU-23) y
bloquear fechas u horas (HU-24).

Solo llama al servicio de disponibilidad y convierte errores en HTTP. Usa la instancia
armada en el router de sedes, la misma que se dispara al guardar un horario (HU-17).

Ambos exigen el token del administrador de la empresa dueña de la sede; las funciones del
administrador de sede quedan fuera de alcance.
"""

from fastapi import APIRouter, Depends, status

from app.api.autenticacion import RESPUESTAS_EMPRESA_PROPIA, autorizacion, solo_administrador_empresa
from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import disponibilidad
from app.domain.bloqueo import MENSAJE_RANGO_CON_RESERVAS, BloqueoCreate, BloqueoResponse
from app.domain.disponibilidad import GeneracionRequest, GeneracionResponse
from app.domain.errores import ErrorDominio

router = APIRouter(prefix="/api/v1")


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


@router.post(
    "/sedes/{sede_id}/servicios/{servicio_id}/horarios",
    tags=["Horarios disponibles (HU-23)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[GeneracionResponse],
    responses={
        400: _error(
            "Fecha con formato inválido, desde anterior a hoy, hasta antes de desde o rango "
            "mayor a 90 días",
            "Formato de fecha no válido. Debe ser YYYY-MM-DD",
            {"desde": "16-11-2026"},
        ),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error(
            "La sede o el servicio no existe, o el servicio no se ofrece en la sede",
            "El servicio no se ofrece en la sede indicada",
            {"servicio_id": 9, "sede_id": 45},
        ),
        422: _error(
            "La sede no tiene horario de atención configurado o el servicio está inactivo",
            "La sede no tiene horario de atención configurado",
            {"sede_id": 46, "servicio_id": 9},
        ),
    },
    summary="Generar los horarios disponibles de un servicio",
    description=(
        "Divide el horario de atención de la sede (HU-17) en bloques del tamaño de la duración "
        "del servicio, para cada fecha del rango (ambas incluidas, máximo 90 días). Los días "
        "sin atención no generan bloques y un bloque que terminaría después del cierre no se "
        "crea. Se excluyen los horarios ocupados por reservas y los bloqueos de agenda (RN-13). "
        "Los bloques del rango reemplazan a los generados antes. También se ejecuta solo, para "
        "los próximos 30 días, cada vez que se guarda el horario de la sede. Exige el token "
        "del administrador de la empresa dueña de la sede."
    ),
)
def generar_horarios(
    sede_id: int, servicio_id: int, datos: GeneracionRequest, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        autorizacion.verificar_sede(usuario, sede_id)
        resultado = disponibilidad.generar(sede_id, servicio_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Horarios generados correctamente", data=resultado)


@router.post(
    "/sedes/{sede_id}/bloqueos",
    tags=["Agenda de la sede (HU-24)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[BloqueoResponse],
    responses={
        400: _error(
            "Fecha u hora con formato inválido, fecha pasada, hora inicial no menor que la final "
            "o motivo vacío",
            "La hora inicial debe ser menor que la hora final",
            {},
        ),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error("La sede no existe", "La sede no existe", {"sede_id": 99}),
        409: _error(
            "El rango se cruza con reservas confirmadas (API-I18); el bloqueo no se guarda",
            MENSAJE_RANGO_CON_RESERVAS,
            {"sede_id": 41, "fecha": "2026-11-05", "reservas_en_rango": 2},
        ),
        503: _error(
            "No hay conexión con la base de datos",
            "El servicio no está disponible en este momento. Intente más tarde",
            {},
        ),
    },
    summary="Bloquear fechas u horas en la agenda de una sede",
    description=(
        "Registra un bloqueo de la sede para una fecha, de la hora inicial a la final, con su "
        "motivo (festivo, mantenimiento…). Para bloquear el día completo se envía el horario de "
        "apertura a cierre. No se permite si el rango se cruza con reservas confirmadas "
        "(API-I18). Al guardarlo se recalculan los horarios disponibles de ese día (RN-13), así "
        "que los bloques del rango dejan de aparecer como libres en HU-36. Exige el token del "
        "administrador de la empresa dueña de la sede."
    ),
)
def bloquear_agenda(sede_id: int, datos: BloqueoCreate, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_sede(usuario, sede_id)
        resultado = disponibilidad.bloquear(sede_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Bloqueo registrado correctamente", data=resultado)

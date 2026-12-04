"""Endpoints de servicios del catálogo: crear o editar (HU-21), asociar a sedes (HU-22) y activar
o desactivar (HU-25). Solo llaman al servicio y convierten errores en HTTP.

Aquí se conecta el servicio de servicios con Reservas, para saber si un servicio tiene
reservas futuras antes de desactivarlo o de quitarle una sede (API-I18), y con Sedes, para
consultar sus datos (API-I17) y regenerar sus horarios (API-I19).

Todos exigen el token del administrador de la empresa dueña del servicio.
"""

from fastapi import APIRouter, Depends, status

from app.api.autenticacion import RESPUESTAS_EMPRESA_PROPIA, autorizacion, solo_administrador_empresa
from app.api.reserva_router import servicio as reservas
from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import servicio as sedes
from app.domain.errores import ErrorDominio
from app.domain.servicio import (
    MENSAJE_DURACION,
    MENSAJE_SERVICIO_CON_RESERVAS,
    ServicioCreate,
    ServicioEstadoResponse,
    ServicioEstadoUpdate,
    ServicioResponse,
    ServicioSedesResponse,
    ServicioSedesUpdate,
    ServicioUpdate,
)
from app.repository.empresa_repository import empresa_repository
from app.repository.servicio_repository import servicio_repository
from app.service.empresa_service import EmpresaService
from app.service.servicio_service import ServicioService

router = APIRouter(prefix="/api/v1")

servicio = ServicioService(servicio_repository, EmpresaService(empresa_repository))
servicio.registrar_contador_reservas(reservas.contar_futuras_servicio)
servicio.registrar_regenerador_sede(sedes.regenerar_disponibilidad)
servicio.registrar_proveedor_sedes(sedes.obtener_sede)


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


ERROR_SIN_CONEXION = _error(
    "No hay conexión con la base de datos",
    "El servicio no está disponible en este momento. Intente más tarde",
    {},
)


@router.post(
    "/empresas/{empresa_id}/servicios",
    tags=["Servicios (HU-21)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[ServicioResponse],
    responses={
        400: _error(
            "Duración que no es múltiplo de 15 minutos, precio menor o igual a cero (RN-11) o "
            "datos incompletos",
            MENSAJE_DURACION,
            {"duracion_min": 50},
        ),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error("La empresa no existe", "La empresa no existe", {"empresa_id": 99}),
        503: ERROR_SIN_CONEXION,
    },
    summary="Crear un servicio",
    description=(
        "Registra un servicio en el catálogo de una empresa aprobada (RN-07) con nombre, "
        "categoría, descripción, duración y precio. La duración es múltiplo de 15 minutos "
        "(máximo 480) y el precio mayor que cero (RN-11). El servicio queda ACTIVE y sin "
        "sedes; se asocia a sus sedes con PUT /servicios/{servicio_id}/sedes (HU-22). Exige el "
        "token del administrador de la empresa."
    ),
)
def crear_servicio(empresa_id: int, datos: ServicioCreate, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        resultado = servicio.crear(empresa_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Servicio creado correctamente", data=resultado)


@router.put(
    "/empresas/{empresa_id}/servicios/{servicio_id}",
    tags=["Servicios (HU-21)"],
    response_model=RespuestaApi[ServicioResponse],
    responses={
        400: _error(
            "Algún campo no es válido (RN-11) o no se envió ninguno",
            "El precio debe ser mayor que cero",
            {"precio": 0},
        ),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error(
            "La empresa no existe, o el servicio no existe o es de otra empresa",
            "El servicio no existe",
            {"servicio_id": 99},
        ),
        503: ERROR_SIN_CONEXION,
    },
    summary="Editar un servicio",
    description=(
        "Edición parcial: solo cambian los campos enviados, con las mismas validaciones de la "
        "creación (RN-11). Si cambia la duración se regeneran los horarios disponibles de sus "
        "sedes (API-I19). Solo empresas aprobadas (RN-07). Exige el token del administrador de "
        "la empresa."
    ),
)
def editar_servicio(
    empresa_id: int, servicio_id: int, datos: ServicioUpdate, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        resultado = servicio.actualizar(empresa_id, servicio_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Servicio actualizado correctamente", data=resultado)


@router.put(
    "/servicios/{servicio_id}/sedes",
    tags=["Servicios (HU-22)"],
    response_model=RespuestaApi[ServicioSedesResponse],
    responses={
        400: _error(
            "Lista vacía o con sedes repetidas",
            "Debe indicar al menos una sede",
            {"sedes": []},
        ),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error("El servicio o una de las sedes no existe", "La sede no existe", {"sede_id": 99}),
        409: _error(
            "Se quita una sede donde el servicio tiene reservas futuras confirmadas (API-I18)",
            "No se puede quitar la sede 45: el servicio tiene reservas futuras en ella",
            {"servicio_id": 9, "sede_id": 45, "reservas_futuras": 2},
        ),
        422: _error(
            "Una sede es de otra empresa o está inactiva (RN-12). No cambia ninguna asociación",
            "La sede 77 no pertenece a la empresa del servicio",
            {"servicio_id": 9, "sede_id": 77},
        ),
        503: ERROR_SIN_CONEXION,
    },
    summary="Asociar un servicio a una o varias sedes",
    description=(
        "Define en qué sedes se ofrece el servicio. La lista enviada reemplaza a la anterior. "
        "Cada sede se consulta en Sedes (API-I17) y debe ser activa y de la misma empresa del "
        "servicio (RN-12). No se puede quitar una sede donde el servicio tiene reservas "
        "futuras confirmadas (API-I18). En las sedes nuevas se generan los horarios "
        "disponibles (API-I19) y el servicio aparece de inmediato en la búsqueda. Exige el token "
        "del administrador de la empresa dueña del servicio."
    ),
)
def asociar_sedes(servicio_id: int, datos: ServicioSedesUpdate, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_servicio(usuario, servicio_id)
        resultado = servicio.asociar_sedes(servicio_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sedes asociadas correctamente", data=resultado)


@router.patch(
    "/servicios/{servicio_id}/estado",
    tags=["Servicios (HU-25)"],
    response_model=RespuestaApi[ServicioEstadoResponse],
    responses={
        400: _error("El estado no es ACTIVE ni INACTIVE", "El campo estado no es válido", {"estado": "BORRADO"}),
        **RESPUESTAS_EMPRESA_PROPIA,
        404: _error("El servicio no existe", "El servicio no existe", {"servicio_id": 99}),
        409: _error(
            "El servicio tiene reservas futuras confirmadas (API-I18) o ya está en ese estado",
            MENSAJE_SERVICIO_CON_RESERVAS,
            {"servicio_id": 9, "reservas_futuras": 4},
        ),
        503: ERROR_SIN_CONEXION,
    },
    summary="Activar o desactivar un servicio",
    description=(
        "INACTIVE retira el servicio del catálogo sin eliminarlo: deja de aparecer en la "
        "búsqueda y no se puede reservar, pero se conservan sus reservas pasadas y sus reseñas. "
        "No se permite desactivarlo si tiene reservas futuras confirmadas (API-I18). ACTIVE lo "
        "vuelve a publicar y regenera los horarios disponibles de sus sedes (API-I19). Solo "
        "empresas aprobadas (RN-07). Exige el token del administrador de la empresa dueña del "
        "servicio."
    ),
)
def cambiar_estado_servicio(
    servicio_id: int, datos: ServicioEstadoUpdate, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        autorizacion.verificar_servicio(usuario, servicio_id)
        resultado = servicio.cambiar_estado(servicio_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Estado del servicio actualizado", data=resultado)

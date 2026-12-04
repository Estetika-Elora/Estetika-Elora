"""Endpoints de sedes (HU-16), de su estado (HU-20) y de su detalle (HU-29). Solo llaman al servicio y convierten errores en HTTP.

Aquí también se arman los servicios de sedes y de disponibilidad (HU-23) y se conectan
entre sí, para que guardar el horario de una sede (HU-17) regenere sus horarios.

Consultar sedes y su detalle es público. Crear, editar, eliminar y activar o desactivar una
sede exige el token del administrador de su empresa.
"""

import os

from fastapi import APIRouter, Depends, status

from app.api.autenticacion import RESPUESTAS_EMPRESA_PROPIA, autorizacion, solo_administrador_empresa
from app.api.respuestas import RESPUESTAS_ERROR, RespuestaApi, RespuestaError, a_http
from app.domain.errores import ErrorDominio
from app.domain.sede import (
    SedeCreate,
    SedeDetalleResponse,
    SedeEstadoResponse,
    SedeEstadoUpdate,
    SedeResponse,
    SedeUpdate,
)
from app.repository.bloque_horario_repository import bloque_horario_repository
from app.repository.bloqueo_repository import bloqueo_repository
from app.repository.empresa_repository import empresa_repository
from app.repository.sede_repository import sede_repository
from app.repository.servicio_repository import servicio_repository
from app.service.disponibilidad_service import DisponibilidadService
from app.service.empresa_service import EmpresaService
from app.service.mapas_service import MapasService
from app.service.sede_service import SedeService
from app.service.servicio_service import ServicioService

router = APIRouter(prefix="/api/v1")

servicio = SedeService(
    sede_repository,
    EmpresaService(empresa_repository),
    MapasService(os.getenv("NOMINATIM_USER_AGENT", "EstetikaElora/0.1 (proyecto academico)")),
    ServicioService(servicio_repository),
)
disponibilidad = DisponibilidadService(
    servicio, ServicioService(servicio_repository), bloque_horario_repository, bloqueo_repository
)
servicio.registrar_regenerador(disponibilidad.regenerar_sede)


@router.post(
    "/empresas/{empresa_id}/sedes",
    tags=["Sedes (HU-16)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[SedeResponse],
    responses={**RESPUESTAS_ERROR, **RESPUESTAS_EMPRESA_PROPIA},
    summary="Registrar una sede con dirección validada en el mapa",
    description=(
        "Crea una sede para una empresa aprobada (RN-07). La dirección se valida con "
        "Nominatim de OpenStreetMap (API-E04) y se guardan su latitud y longitud. Exige el "
        "token del administrador de la empresa."
    ),
)
def crear_sede(empresa_id: int, datos: SedeCreate, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        sede = servicio.crear(empresa_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sede registrada correctamente", data=sede)


@router.get(
    "/empresas/{empresa_id}/sedes",
    tags=["Sedes (HU-16)"],
    response_model=RespuestaApi[list[SedeResponse]],
    responses={404: RESPUESTAS_ERROR[404]},
    summary="Listar las sedes de una empresa",
)
def listar_sedes(empresa_id: int):
    try:
        sedes = servicio.listar(empresa_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sedes consultadas correctamente", data=sedes)


@router.get(
    "/empresas/{empresa_id}/sedes/{sede_id}",
    tags=["Sedes (HU-16)"],
    response_model=RespuestaApi[SedeResponse],
    responses={404: RESPUESTAS_ERROR[404]},
    summary="Consultar una sede",
)
def obtener_sede(empresa_id: int, sede_id: int):
    try:
        sede = servicio.obtener(empresa_id, sede_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sede consultada correctamente", data=sede)


@router.put(
    "/empresas/{empresa_id}/sedes/{sede_id}",
    tags=["Sedes (HU-16)"],
    response_model=RespuestaApi[SedeResponse],
    responses={**RESPUESTAS_ERROR, **RESPUESTAS_EMPRESA_PROPIA},
    summary="Editar una sede",
    description=(
        "Edición parcial: solo se cambian los campos enviados. Si cambia la dirección o la "
        "ciudad, se vuelve a validar en el mapa. Exige el token del administrador de la empresa."
    ),
)
def actualizar_sede(
    empresa_id: int, sede_id: int, datos: SedeUpdate, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        sede = servicio.actualizar(empresa_id, sede_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sede actualizada correctamente", data=sede)


@router.delete(
    "/empresas/{empresa_id}/sedes/{sede_id}",
    tags=["Sedes (HU-16)"],
    response_model=RespuestaApi[SedeResponse],
    responses={**RESPUESTAS_EMPRESA_PROPIA, 404: RESPUESTAS_ERROR[404]},
    summary="Eliminar una sede",
    description="Exige el token del administrador de la empresa.",
)
def eliminar_sede(empresa_id: int, sede_id: int, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        sede = servicio.eliminar(empresa_id, sede_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Sede eliminada correctamente", data=sede)


@router.patch(
    "/sedes/{sede_id}/estado",
    tags=["Sedes (HU-20)"],
    response_model=RespuestaApi[SedeEstadoResponse],
    responses={
        **RESPUESTAS_ERROR,
        **RESPUESTAS_EMPRESA_PROPIA,
        409: {
            "model": RespuestaError,
            "description": "La sede tiene reservas futuras confirmadas (RN-10) o ya está en ese estado",
            "content": {
                "application/json": {
                    "example": {
                        "message": "No se puede desactivar la sede porque tiene reservas futuras confirmadas",
                        "data": {"sede_id": 41, "reservas_futuras": 3},
                        "success": False,
                    }
                }
            },
        },
    },
    summary="Activar o desactivar una sede",
    description=(
        "INACTIVE retira la sede: no se puede consultar su disponibilidad ni reservar en ella. "
        "No se permite desactivarla si tiene reservas futuras confirmadas (RN-10, API-I18). "
        "ACTIVE la vuelve a publicar y regenera sus horarios disponibles (API-I19). "
        "Solo empresas aprobadas (RN-07). Exige el token del administrador de la empresa dueña "
        "de la sede."
    ),
)
def cambiar_estado_sede(sede_id: int, datos: SedeEstadoUpdate, usuario: dict = Depends(solo_administrador_empresa)):
    try:
        autorizacion.verificar_sede(usuario, sede_id)
        resultado = servicio.cambiar_estado(sede_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Estado de la sede actualizado", data=resultado)


@router.get(
    "/sedes/{sede_id}",
    tags=["Sedes (HU-29)"],
    response_model=RespuestaApi[SedeDetalleResponse],
    responses={
        404: {
            "model": RespuestaError,
            "description": "La sede no existe o está inactiva",
            "content": {
                "application/json": {
                    "example": {
                        "message": "La sede no existe o no está activa",
                        "data": {"sede_id": 45},
                        "success": False,
                    }
                }
            },
        },
        503: RESPUESTAS_ERROR[503],
    },
    summary="Consultar el detalle de una sede",
    description=(
        "Detalle público de una sede activa, sin sesión iniciada: datos de la sede y de su "
        "empresa (API-I17), servicios activos con precio y duración, horas mínimas de la "
        "política de cancelación de la empresa (API-I02) y las últimas 5 reseñas visibles con "
        "la calificación promedio (API-I16); las reseñas ocultas por moderación no aparecen. "
        "Mientras no exista el módulo de reseñas, ultimas_resenas sale vacío y "
        "calificacion_promedio en null. Una sede inactiva responde 404."
    ),
)
def consultar_detalle_sede(sede_id: int):
    try:
        detalle = servicio.obtener_detalle(sede_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Consulta de sede exitosa", data=detalle)

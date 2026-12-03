"""Endpoints de empresas (HU-11, HU-12, HU-13, HU-14, HU-15 y HU-19). La lógica de negocio vive
en EmpresaService.

El perfil público (HU-15) usa el servicio de sedes, que reúne las sedes activas y sus reseñas.

La carga de documentos (HU-12) y la edición de la empresa (HU-14) reciben multipart/form-data
porque incluyen archivos.

Permisos: registrar la empresa (HU-11), consultarla por id y su perfil público (HU-15) son
públicos. Listar todas las empresas y aprobarlas o rechazarlas (HU-13) exige el token de un
administrador de la plataforma. Cargar documentos (HU-12) exige el token del representante de
la empresa, con cualquier rol, porque antes de la aprobación su cuenta todavía es «usuario».
Editar la empresa (HU-14) y su política de cancelación (HU-19) exige el token de su
administrador de empresa.
"""

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from pydantic import ValidationError

from app.api.autenticacion import (
    ERROR_401,
    RESPUESTAS_AUTENTICACION,
    RESPUESTAS_EMPRESA_PROPIA,
    autorizacion,
    error_403,
    solo_administrador_empresa,
    solo_administrador_plataforma,
    usuario_actual,
)
from app.api.respuestas import (
    RESPUESTAS_ERROR,
    RespuestaApi,
    RespuestaError,
    a_http,
    error_validacion,
)
from app.api.sede_router import servicio as sedes
from app.domain.documento import (
    MENSAJE_DOCUMENTOS_INCOMPLETOS,
    MENSAJE_TAMANO_DOCUMENTO,
    ArchivoDocumento,
    TipoDocumento,
)
from app.domain.empresa import (
    MENSAJE_EMPRESA_NO_DISPONIBLE,
    CambioEstadoEmpresa,
    CambioEstadoEmpresaResponse,
    DocumentosEmpresaResponse,
    EmpresaCreate,
    EmpresaPerfilResponse,
    EmpresaResponse,
    EmpresaUpdate,
    EstadoEmpresa,
    PerfilPublicoEmpresaResponse,
    PoliticaCancelacionResponse,
    PoliticaCancelacionUpdate,
)
from app.domain.errores import ErrorDominio
from app.domain.imagen import TAMANO_MAXIMO_BYTES, ArchivoImagen
from app.domain.usuario import MENSAJE_SIN_PERMISOS
from app.repository.empresa_repository import empresa_repository
from app.repository.usuario_repository import usuario_repository
from app.service.almacenamiento_service import crear_almacenamiento
from app.service.correo_service import crear_servicio_correo
from app.service.empresa_service import EmpresaService
from app.service.rol_usuario_service import RolUsuarioService

router = APIRouter(prefix="/api/v1")

servicio = EmpresaService(
    repositorio=empresa_repository,
    correo=crear_servicio_correo(),
    almacenamiento=crear_almacenamiento(),
    usuarios=usuario_repository,
    servicio_roles=RolUsuarioService(usuario_repository),
)

RESPUESTAS_EMPRESA = {
    **RESPUESTAS_ERROR,
    409: {"model": RespuestaError, "description": "El NIT ya se encuentra registrado"},
}


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


@router.post(
    "/empresas",
    tags=["Empresas (HU-11)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[EmpresaResponse],
    responses=RESPUESTAS_EMPRESA,
    summary="Registrar una empresa en Estetika Elora",
    description=(
        "Registra una empresa con NIT único. La solicitud queda en estado "
        "PENDING_APPROVAL y se envía un correo de confirmación al representante (API-E03)."
    ),
)
def crear_empresa(datos: EmpresaCreate):
    try:
        empresa = servicio.registrar(datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Empresa registrada, pendiente de aprobación", data=empresa)


@router.get(
    "/empresas",
    tags=["Empresas (HU-11)"],
    response_model=RespuestaApi[list[EmpresaResponse]],
    responses=RESPUESTAS_AUTENTICACION,
    summary="Obtener todas las empresas",
    description=(
        "Lista todas las empresas con su estado y los datos del representante. Exige el token "
        "de un administrador de la plataforma."
    ),
)
def listar_empresas(administrador: dict = Depends(solo_administrador_plataforma)):
    return RespuestaApi(message="Empresas consultadas correctamente", data=servicio.listar())


@router.get(
    "/empresas/{empresa_id}",
    tags=["Empresas (HU-11)"],
    response_model=RespuestaApi[EmpresaResponse],
    responses=RESPUESTAS_ERROR,
    summary="Obtener empresa por ID",
)
def obtener_empresa(empresa_id: int):
    try:
        empresa = servicio.obtener(empresa_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Empresa consultada correctamente", data=empresa)


def _leer_documento(archivo: UploadFile | None) -> ArchivoDocumento | None:
    """Pasa el archivo subido a un objeto del dominio; lee como máximo 5 MB + 1 byte."""
    if archivo is None or not archivo.filename:
        return None
    return ArchivoDocumento(
        nombre=archivo.filename,
        tipo_contenido=archivo.content_type or "",
        contenido=archivo.file.read(TAMANO_MAXIMO_BYTES + 1),
    )


@router.post(
    "/empresas/{empresa_id}/documentos",
    tags=["Empresas (HU-12)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[DocumentosEmpresaResponse],
    responses={
        400: _error(
            "Ningún archivo enviado, archivo vacío, formato distinto de PDF/JPG/PNG o más de 5 MB",
            MENSAJE_TAMANO_DOCUMENTO,
            {"empresa_id": 19, "tipo": "camara_comercio"},
        ),
        401: ERROR_401,
        403: error_403(
            "El correo de la cuenta del token no es el del representante de la empresa, o la "
            "cuenta está suspendida",
            data={"empresa_id": 19},
        ),
        404: _error("La empresa no existe", "La empresa no existe", {"empresa_id": 99}),
        409: _error(
            "La empresa ya está aprobada",
            "La empresa ya está aprobada, no necesita cargar documentos",
            {"empresa_id": 18, "estado": "APPROVED"},
        ),
        503: _error(
            "El almacenamiento de documentos no está disponible (API-E05)",
            "No fue posible almacenar las imágenes en este momento",
            {},
        ),
    },
    summary="Cargar el RUT, la cámara de comercio y el permiso sanitario de la empresa",
    description=(
        "Recibe uno o varios documentos legales en multipart/form-data: rut, camara_comercio y "
        "permiso_sanitario. Cada uno debe ser PDF, JPG o PNG de máximo 5 MB; si alguno no "
        "cumple no se guarda ninguno. Los archivos se suben al almacenamiento en la nube "
        "(API-E05) y reemplazan al documento anterior del mismo tipo. Cuando la empresa tiene "
        "los tres documentos (RN-08) la solicitud queda en READY_FOR_REVIEW; si falta alguno "
        "sigue en PENDING_APPROVAL. Exige el token del representante: la cuenta registrada con "
        "el correo del representante de la empresa."
    ),
)
def cargar_documentos(
    empresa_id: int,
    rut: UploadFile | None = File(None, description="RUT de la empresa (PDF, JPG o PNG)"),
    camara_comercio: UploadFile | None = File(
        None, description="Certificado de cámara de comercio (PDF, JPG o PNG)"
    ),
    permiso_sanitario: UploadFile | None = File(None, description="Permiso sanitario (PDF, JPG o PNG)"),
    usuario: dict = Depends(usuario_actual),
):
    try:
        autorizacion.verificar_representante(usuario, empresa_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    recibidos = {
        TipoDocumento.RUT: _leer_documento(rut),
        TipoDocumento.CAMARA_COMERCIO: _leer_documento(camara_comercio),
        TipoDocumento.PERMISO_SANITARIO: _leer_documento(permiso_sanitario),
    }
    archivos = {tipo: archivo for tipo, archivo in recibidos.items() if archivo is not None}
    try:
        resultado = servicio.cargar_documentos(empresa_id, archivos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Documentos cargados correctamente", data=resultado)


@router.patch(
    "/empresas/{empresa_id}/estado",
    tags=["Empresas (HU-13)"],
    response_model=RespuestaApi[CambioEstadoEmpresaResponse],
    responses={
        400: _error(
            "La decisión no es aprobar ni rechazar, o se rechaza sin observaciones",
            "Las observaciones son obligatorias para rechazar una empresa",
            {},
        ),
        401: ERROR_401,
        403: _error(
            "Quien decide no es un administrador de la plataforma activo",
            MENSAJE_SIN_PERMISOS,
            {"usuario_id": 125, "rol": "usuario"},
        ),
        404: _error(
            "La empresa no existe o el representante no tiene una cuenta registrada",
            "La empresa no existe",
            {"empresa_id": 99},
        ),
        409: _error(
            "La empresa no está READY_FOR_REVIEW",
            "La empresa no se encuentra lista para revisión",
            {"empresa_id": 19, "estado": "PENDING_APPROVAL"},
        ),
        422: _error(
            "Se intenta aprobar sin los tres documentos legales (RN-08)",
            MENSAJE_DOCUMENTOS_INCOMPLETOS,
            {"empresa_id": 19, "documentos_faltantes": ["permiso_sanitario"]},
        ),
        503: _error(
            "El correo de notificación no se pudo enviar (API-E03); la decisión no se guarda",
            "No fue posible enviar el correo en este momento",
            {},
        ),
    },
    summary="Aprobar o rechazar la solicitud de registro de una empresa",
    description=(
        "El administrador de la plataforma aprueba o rechaza una empresa READY_FOR_REVIEW. "
        "Para aprobar, la empresa debe tener RUT, cámara de comercio y permiso sanitario "
        "(RN-08); al aprobar se asigna el rol administrador_empresa al representante (API-I15) "
        "y la empresa puede publicar (RN-07). Para rechazar las observaciones son "
        "obligatorias. El resultado se notifica al representante por correo (API-E03). Exige "
        "el token de un administrador de la plataforma. Para aprobar, el representante debe "
        "tener una cuenta registrada con su correo; si no la tiene responde 404 y la empresa "
        "sigue READY_FOR_REVIEW."
    ),
)
def cambiar_estado_empresa(
    empresa_id: int, datos: CambioEstadoEmpresa, administrador: dict = Depends(solo_administrador_plataforma)
):
    try:
        resultado = servicio.cambiar_estado(empresa_id, datos, administrador["usuario_id"])
    except ErrorDominio as error:
        raise a_http(error) from error
    aprobada = resultado.estado == EstadoEmpresa.APPROVED
    mensaje = "Empresa aprobada correctamente" if aprobada else "Empresa rechazada correctamente"
    return RespuestaApi(message=mensaje, data=resultado)


RESPUESTAS_EDITAR_EMPRESA = {
    400: {
        "model": RespuestaError,
        "description": "Datos inválidos o intento de cambiar el NIT o la razón social",
    },
    **RESPUESTAS_EMPRESA_PROPIA,
    404: RESPUESTAS_ERROR[404],
    503: {"model": RespuestaError, "description": "El almacenamiento de imágenes no está disponible"},
}


def _leer_logo(archivo: UploadFile | None) -> ArchivoImagen | None:
    """Pasa el logo subido a un objeto del dominio; lee como máximo 5 MB + 1 byte."""
    if archivo is None or not archivo.filename:
        return None
    return ArchivoImagen(
        nombre=archivo.filename,
        tipo_contenido=archivo.content_type or "",
        contenido=archivo.file.read(TAMANO_MAXIMO_BYTES + 1),
    )


@router.put(
    "/empresas/{empresa_id}",
    tags=["Empresas (HU-14)"],
    response_model=RespuestaApi[EmpresaPerfilResponse],
    responses=RESPUESTAS_EDITAR_EMPRESA,
    summary="Editar la información de la empresa",
    description=(
        "Edición parcial del perfil comercial: solo se cambian los campos enviados "
        "(descripción, teléfono, correo de contacto y logo). El NIT y la razón social no se "
        "pueden modificar (RN-06): si se envían con un valor distinto se responde 400. "
        "El logo (JPG, PNG o WEBP, máximo 5 MB) se guarda en el almacenamiento (API-E05) y "
        "reemplaza al anterior. Exige el token del administrador de la empresa: con el de otra "
        "empresa responde 403."
    ),
)
def editar_empresa(
    empresa_id: int,
    descripcion: str | None = Form(
        None, examples=["Centro de estética facial y corporal con 3 sedes en Bucaramanga"]
    ),
    telefono: str | None = Form(None, description="10 dígitos", examples=["6076345120"]),
    correo_contacto: str | None = Form(None, examples=["contacto@bellapiel.com"]),
    nit: str | None = Form(None, description="No modificable: solo se compara con el actual"),
    razon_social: str | None = Form(
        None, description="No modificable: solo se compara con la actual"
    ),
    logo: UploadFile | None = File(None, description="Opcional: reemplaza el logo actual"),
    usuario: dict = Depends(solo_administrador_empresa),
):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    try:
        datos = EmpresaUpdate(
            nit=nit,
            razon_social=razon_social,
            descripcion=descripcion,
            telefono=telefono,
            correo_contacto=correo_contacto,
        )
    except ValidationError as error:
        raise error_validacion(error.errors()) from error
    try:
        empresa = servicio.actualizar_perfil(empresa_id, datos, _leer_logo(logo))
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Empresa actualizada correctamente", data=empresa)


@router.put(
    "/empresas/{empresa_id}/politica-cancelacion",
    tags=["Empresas (HU-19)"],
    response_model=RespuestaApi[PoliticaCancelacionResponse],
    responses={**RESPUESTAS_ERROR, **RESPUESTAS_EMPRESA_PROPIA},
    summary="Configurar la política de cancelación de la empresa",
    description=(
        "Define cuántas horas antes de la cita se puede cancelar o reprogramar una reserva "
        "(RN-24). El valor debe estar entre 1 y 72 horas y aplica a todas las sedes de la "
        "empresa. Solo empresas aprobadas (RN-07). Si no se configura, se aplican 24 horas. "
        "Exige el token del administrador de la empresa."
    ),
)
def configurar_politica_cancelacion(
    empresa_id: int, datos: PoliticaCancelacionUpdate, usuario: dict = Depends(solo_administrador_empresa)
):
    try:
        autorizacion.verificar_empresa(usuario, empresa_id)
        politica = servicio.configurar_politica_cancelacion(empresa_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Política de cancelación guardada", data=politica)


@router.get(
    "/empresas/{empresa_id}/perfil-publico",
    tags=["Empresas (HU-15)"],
    response_model=RespuestaApi[PerfilPublicoEmpresaResponse],
    responses={
        404: _error(
            "La empresa no existe o no está aprobada (RN-07)",
            MENSAJE_EMPRESA_NO_DISPONIBLE,
            {"empresa_id": 20},
        ),
        503: RESPUESTAS_ERROR[503],
    },
    summary="Consultar el perfil público de una empresa",
    description=(
        "Perfil público de una empresa aprobada (RN-07), sin sesión iniciada: razón social, "
        "descripción, logo, solo sus sedes activas (RN-14) y la calificación promedio de las "
        "reseñas visibles de esas sedes (API-I16). Si todavía no tiene reseñas, la calificación "
        "sale en null. Una empresa pendiente, rechazada o inexistente responde 404."
    ),
)
def consultar_perfil_publico(empresa_id: int):
    try:
        perfil = sedes.obtener_perfil_publico_empresa(empresa_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Consulta de perfil exitosa", data=perfil)

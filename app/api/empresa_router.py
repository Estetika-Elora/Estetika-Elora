
"""Endpoints de empresas (HU-11, HU-14, HU-15, HU-19 y FUN-13).

La lógica de negocio vive en EmpresaService.

El perfil público (HU-15) usa el servicio de sedes, que reúne las sedes
activas y sus reseñas.

La edición de la empresa (HU-14) recibe multipart/form-data porque
puede incluir el logo.

La aprobación y el rechazo (FUN-13) requieren JWT y el rol
administrador_plataforma.
"""

import os

import jwt

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Path,
    UploadFile,
    status,
)
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)

from pydantic import ValidationError

from app.api.respuestas import (
    RESPUESTAS_ERROR,
    RespuestaApi,
    RespuestaError,
    a_http,
    error_validacion,
    cuerpo_error,
)

from app.api.sede_router import servicio as sedes

from app.domain.empresa import (
    EmpresaCreate,
    EmpresaPerfilResponse,
    EmpresaResponse,
    MENSAJE_EMPRESA_NO_DISPONIBLE,
    EmpresaUpdate,
    PerfilPublicoEmpresaResponse,
    PoliticaCancelacionResponse,
    PoliticaCancelacionUpdate,
    CambioEstadoEmpresa,
    CambioEstadoEmpresaResponse,
    EstadoEmpresa,
)

from app.domain.errores import ErrorDominio

from app.domain.usuario import (
    EstadoCuenta,
    Rol,
)

from app.domain.imagen import (
    TAMANO_MAXIMO_BYTES,
    ArchivoImagen,
)

from app.repository.empresa_repository import empresa_repository
from app.repository.usuario_repository import usuario_repository

from app.service.almacenamiento_service import crear_almacenamiento
from app.service.correo_service import crear_servicio_correo
from app.service.empresa_service import EmpresaService
from app.service.rol_usuario_service import RolUsuarioService
from app.service import seguridad_service


router = APIRouter(prefix="/api/v1")


# ==========================================================
# INSTANCIAS DE LOS SERVICIOS
# ==========================================================

servicio_roles = RolUsuarioService(usuario_repository)

servicio = EmpresaService(
    repositorio=empresa_repository,
    correo=crear_servicio_correo(),
    almacenamiento=crear_almacenamiento(),
    usuarios=usuario_repository,
    servicio_roles=servicio_roles,
)


# ==========================================================
# RESPUESTAS GENERALES
# ==========================================================

RESPUESTAS_EMPRESA = {
    **RESPUESTAS_ERROR,
    409: {
        "model": RespuestaError,
        "description": "El NIT ya se encuentra registrado",
    },
}


# ==========================================================
# AUTENTICACIÓN Y AUTORIZACIÓN JWT
# FUN-13: SOLO ADMINISTRADOR DE PLATAFORMA
# ==========================================================

esquema_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="JWT",
)


def obtener_administrador_plataforma(
    credenciales: HTTPAuthorizationCredentials | None = Depends(
        esquema_bearer
    ),
) -> dict:
    """
    Verifica el token JWT y comprueba que el usuario tenga:

    - Token válido y vigente.
    - Cuenta existente.
    - Cuenta en estado ACTIVE.
    - Rol administrador_plataforma.

    El identificador del administrador se obtiene del JWT
    y no de los datos enviados en el body.
    """

    # 1. Verificar que se haya enviado el token.

    if credenciales is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=cuerpo_error(
                "Debe iniciar sesión para realizar esta acción",
                {},
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 2. Obtener la clave secreta configurada en el proyecto.

    secreto = os.getenv("SECRET_KEY", "").strip()

    if not secreto:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=cuerpo_error(
                "El servicio de autenticación no está configurado",
                {},
            ),
        )

    # 3. Decodificar y verificar el JWT.

    try:
        payload = jwt.decode(
            credenciales.credentials,
            secreto,
            algorithms=[seguridad_service.ALGORITMO_JWT],
        )

        usuario_id = int(payload["sub"])

    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=cuerpo_error(
                "El token es inválido o ha vencido",
                {},
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 4. Consultar el usuario actual.

    usuario = usuario_repository.obtener_por_id(usuario_id)

    if usuario is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=cuerpo_error(
                "La sesión no corresponde a un usuario válido",
                {"usuario_id": usuario_id},
            ),
        )

    # 5. Obtener rol y estado actuales.

    rol_actual = usuario.get("rol")
    estado_actual = usuario.get("estado")

    try:
        if not isinstance(rol_actual, Rol):
            rol_actual = Rol(rol_actual)

        if not isinstance(estado_actual, EstadoCuenta):
            estado_actual = EstadoCuenta(estado_actual)

    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=cuerpo_error(
                "El usuario no tiene un rol o estado válido",
                {"usuario_id": usuario_id},
            ),
        )

    # 6. Comprobar el rol incluido en el JWT y el rol actual.

    if (
        payload.get("rol") != Rol.ADMINISTRADOR_PLATAFORMA.value
        or rol_actual != Rol.ADMINISTRADOR_PLATAFORMA
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=cuerpo_error(
                "No tiene permisos para realizar esta acción. "
                "Se requiere el rol administrador_plataforma",
                {"usuario_id": usuario_id},
            ),
        )

    # 7. Comprobar que la cuenta esté activa.

    if estado_actual != EstadoCuenta.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=cuerpo_error(
                "La cuenta del administrador no está activa",
                {"usuario_id": usuario_id},
            ),
        )

    return usuario


# ==========================================================
# HU-11: REGISTRAR EMPRESA
# ==========================================================

@router.post(
    "/empresas",
    tags=["Empresas (HU-11)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[EmpresaResponse],
    responses=RESPUESTAS_EMPRESA,
    summary="Registrar una empresa en Estetika Elora",
    description=(
        "Registra una empresa con NIT único. La solicitud queda en estado "
        "PENDING_APPROVAL y se envía un correo de confirmación "
        "al representante (API-E03)."
    ),
)
def crear_empresa(datos: EmpresaCreate):

    try:
        empresa = servicio.registrar(datos)

    except ErrorDominio as error:
        raise a_http(error) from error

    return RespuestaApi(
        message="Empresa registrada, pendiente de aprobación",
        data=empresa,
    )


# ==========================================================
# HU-11: LISTAR EMPRESAS
# ==========================================================

@router.get(
    "/empresas",
    tags=["Empresas (HU-11)"],
    response_model=RespuestaApi[list[EmpresaResponse]],
    responses=RESPUESTAS_ERROR,
    summary="Obtener todas las empresas",
)
def listar_empresas():

    empresas = servicio.listar()

    return RespuestaApi(
        message="Empresas consultadas correctamente",
        data=empresas,
    )


# ==========================================================
# HU-11: OBTENER EMPRESA POR ID
# ==========================================================

@router.get(
    "/empresas/{empresa_id}",
    tags=["Empresas (HU-11)"],
    response_model=RespuestaApi[EmpresaResponse],
    responses=RESPUESTAS_ERROR,
    summary="Obtener empresa por ID",
)
def obtener_empresa(empresa_id: int):
    """Obtiene una empresa mediante su identificador."""

    try:
        empresa = servicio.obtener(empresa_id)

    except ErrorDominio as error:
        raise a_http(error) from error

    return RespuestaApi(
        message="Empresa consultada correctamente",
        data=empresa,
    )


# ==========================================================
# HU-14: EDITAR EMPRESA
# ==========================================================

RESPUESTAS_EDITAR_EMPRESA = {
    400: {
        "model": RespuestaError,
        "description": (
            "Datos inválidos o intento de cambiar el NIT "
            "o la razón social"
        ),
    },
    404: RESPUESTAS_ERROR[404],
    503: {
        "model": RespuestaError,
        "description": (
            "El almacenamiento de imágenes no está disponible"
        ),
    },
}


def _leer_logo(
    archivo: UploadFile | None,
) -> ArchivoImagen | None:
    """Lee como máximo 5 MB + 1 byte del logo."""

    if archivo is None or not archivo.filename:
        return None

    return ArchivoImagen(
        nombre=archivo.filename,
        tipo_contenido=archivo.content_type or "",
        contenido=archivo.file.read(
            TAMANO_MAXIMO_BYTES + 1
        ),
    )


@router.put(
    "/empresas/{empresa_id}",
    tags=["Empresas (HU-14)"],
    response_model=RespuestaApi[EmpresaPerfilResponse],
    responses=RESPUESTAS_EDITAR_EMPRESA,
    summary="Editar la información de la empresa",
    description=(
        "Edición parcial del perfil comercial: solo se cambian "
        "los campos enviados (descripción, teléfono, correo de "
        "contacto y logo). El NIT y la razón social no se pueden "
        "modificar (RN-06). El logo admite JPG, PNG o WEBP, "
        "con máximo 5 MB."
    ),
)
def editar_empresa(
    empresa_id: int,

    descripcion: str | None = Form(
        None,
        examples=[
            "Centro de estética facial y corporal "
            "con 3 sedes en Bucaramanga"
        ],
    ),

    telefono: str | None = Form(
        None,
        description="10 dígitos",
        examples=["6076345120"],
    ),

    correo_contacto: str | None = Form(
        None,
        examples=["contacto@bellapiel.com"],
    ),

    nit: str | None = Form(
        None,
        description="No modificable: solo se compara con el actual",
    ),

    razon_social: str | None = Form(
        None,
        description="No modificable: solo se compara con la actual",
    ),

    logo: UploadFile | None = File(
        None,
        description="Opcional: reemplaza el logo actual",
    ),
):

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
        empresa = servicio.actualizar_perfil(
            empresa_id,
            datos,
            _leer_logo(logo),
        )

    except ErrorDominio as error:
        raise a_http(error) from error

    return RespuestaApi(
        message="Empresa actualizada correctamente",
        data=empresa,
    )


# ==========================================================
# HU-19: POLÍTICA DE CANCELACIÓN
# ==========================================================

@router.put(
    "/empresas/{empresa_id}/politica-cancelacion",
    tags=["Empresas (HU-19)"],
    response_model=RespuestaApi[PoliticaCancelacionResponse],
    responses=RESPUESTAS_ERROR,
    summary="Configurar la política de cancelación de la empresa",
    description=(
        "Define cuántas horas antes de la cita se puede cancelar "
        "o reprogramar una reserva (RN-24). El valor debe estar "
        "entre 1 y 72 horas y aplica a todas las sedes de la empresa. "
        "Solo empresas aprobadas (RN-07). Si no se configura, "
        "se aplican 24 horas."
    ),
)
def configurar_politica_cancelacion(
    empresa_id: int,
    datos: PoliticaCancelacionUpdate,
):

    try:
        politica = servicio.configurar_politica_cancelacion(
            empresa_id,
            datos,
        )

    except ErrorDominio as error:
        raise a_http(error) from error

    return RespuestaApi(
        message="Política de cancelación guardada",
        data=politica,
    )


# ==========================================================
# HU-15: PERFIL PÚBLICO DE EMPRESA
# ==========================================================

@router.get(
    "/empresas/{empresa_id}/perfil-publico",
    tags=["Empresas (HU-15)"],
    response_model=RespuestaApi[PerfilPublicoEmpresaResponse],
    responses={
        404: {
            "model": RespuestaError,
            "description": (
                "La empresa no existe o no está aprobada (RN-07)"
            ),
            "content": {
                "application/json": {
                    "example": {
                        "message": MENSAJE_EMPRESA_NO_DISPONIBLE,
                        "data": {"empresa_id": 20},
                        "success": False,
                    }
                }
            },
        },
        503: RESPUESTAS_ERROR[503],
    },
    summary="Consultar el perfil público de una empresa",
    description=(
        "Perfil público de una empresa aprobada (RN-07), sin sesión "
        "iniciada: razón social, descripción, logo, solo sus sedes "
        "activas (RN-14) y la calificación promedio de las reseñas "
        "visibles de esas sedes (API-I16). Si todavía no tiene "
        "reseñas, la calificación sale en null. Una empresa pendiente, "
        "rechazada o inexistente responde 404."
    ),
)
def consultar_perfil_publico(empresa_id: int):

    try:
        perfil = sedes.obtener_perfil_publico_empresa(
            empresa_id
        )

    except ErrorDominio as error:
        raise a_http(error) from error

    return RespuestaApi(
        message="Consulta de perfil exitosa",
        data=perfil,
    )


# ==========================================================
# FUN-13 / PRO-13: APROBAR O RECHAZAR EMPRESA
# ==========================================================

RESPUESTAS_CAMBIO_ESTADO = {
    **RESPUESTAS_ERROR,

    200: {
        "description": (
            "Empresa aprobada o rechazada correctamente"
        ),
        "content": {
            "application/json": {
                "example": {
                    "message": "Empresa aprobada correctamente",
                    "data": {
                        "empresa_id": 18,
                        "razon_social": "Spa Bella Piel S.A.S.",
                        "estado": "APPROVED",
                        "observaciones": (
                            "Documentos completos y vigentes"
                        ),
                        "rol_asignado": "administrador_empresa",
                    },
                    "success": True,
                }
            }
        },
    },

    401: {
        "model": RespuestaError,
        "description": (
            "Token JWT ausente, inválido o vencido"
        ),
    },

    403: {
        "model": RespuestaError,
        "description": (
            "El usuario no tiene rol de administrador de plataforma"
        ),
    },

    404: {
        "model": RespuestaError,
        "description": (
            "La empresa o el representante no existe"
        ),
    },

    409: {
        "model": RespuestaError,
        "description": (
            "La empresa no está lista para revisión"
        ),
    },

    422: {
        "model": RespuestaError,
        "description": (
            "La empresa tiene documentos faltantes o vencidos"
        ),
        "content": {
            "application/json": {
                "example": {
                    "message": (
                        "La empresa no tiene cargados "
                        "todos los documentos legales"
                    ),
                    "data": {
                        "empresa_id": 18,
                        "documentos_faltantes": [
                            "permiso_sanitario"
                        ],
                    },
                    "success": False,
                }
            }
        },
    },

    503: {
        "model": RespuestaError,
        "description": (
            "El servicio de correo o autenticación no está disponible"
        ),
    },
}


@router.patch(
    "/empresas/{empresa_id}/estado",
    tags=["Empresas (FUN-13)"],
    response_model=RespuestaApi[CambioEstadoEmpresaResponse],
    responses=RESPUESTAS_CAMBIO_ESTADO,
    summary="Aprobar o rechazar una solicitud de registro empresarial",
    description=(
        "Permite al administrador de la plataforma revisar y aprobar "
        "o rechazar una solicitud de registro empresarial.\n\n"
        "Requiere autenticación JWT y el rol administrador_plataforma.\n\n"
        "Para aprobar, la empresa debe estar READY_FOR_REVIEW y tener "
        "RUT, cámara de comercio y permiso sanitario cargados y vigentes.\n\n"
        "Al aprobar se asigna el rol administrador_empresa al "
        "representante (API-I15).\n\n"
        "Al aprobar o rechazar se notifica el resultado al representante "
        "por correo electrónico (API-E03).\n\n"
        "Para rechazar son obligatorias las observaciones."
    ),
)
def cambiar_estado_empresa(
    empresa_id: int = Path(
        ...,
        gt=0,
        description="Identificador de la empresa que se va a revisar",
    ),

    datos: CambioEstadoEmpresa = Body(
        ...,
        examples=[
            {
                "decision": "aprobar",
                "observaciones": "Documentos completos y vigentes",
            },
            {
                "decision": "rechazar",
                "observaciones": (
                    "El permiso sanitario se encuentra vencido"
                ),
            },
        ],
    ),

    administrador: dict = Depends(
        obtener_administrador_plataforma
    ),
):
    """
    Ejecuta la decisión de aprobación o rechazo.

    La identidad del administrador proviene del JWT verificado.
    """

    try:
        resultado = servicio.cambiar_estado(
            empresa_id=empresa_id,
            datos=datos,
            administrador_id=administrador["usuario_id"],
        )

    except ErrorDominio as error:
        raise a_http(error) from error

    # Determinar el mensaje de acuerdo con la decisión.
    if resultado.estado == EstadoEmpresa.APPROVED:
        mensaje = "Empresa aprobada correctamente"
    else:
        mensaje = "Empresa rechazada correctamente"

    return RespuestaApi(
        message=mensaje,
        data=resultado,
    )
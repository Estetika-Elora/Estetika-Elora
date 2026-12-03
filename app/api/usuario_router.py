"""Endpoints de usuarios (HU-01, HU-03, HU-04, HU-06, HU-07). Solo llaman al servicio y convierten errores en HTTP.

La edición del perfil (HU-04) recibe multipart/form-data porque puede incluir la foto.
El registro, la activación y la recuperación de contraseña son públicos. Editar el perfil exige
el token del mismo usuario; los roles (HU-06) y el estado de las cuentas (HU-07), el token de un
administrador de la plataforma.
"""

import os

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from pydantic import ValidationError

from app.api.autenticacion import (
    ERROR_401,
    autorizacion,
    error_403,
    solo_administrador_plataforma,
    usuario_actual,
)
from app.api.respuestas import RespuestaApi, RespuestaError, a_http, error_validacion
from app.domain.errores import ErrorDominio
from app.domain.imagen import TAMANO_MAXIMO_BYTES, ArchivoImagen
from app.domain.usuario import (
    MENSAJE_MOTIVO_OBLIGATORIO,
    MENSAJE_SIN_PERMISOS,
    CambioContrasena,
    CambioEstadoCuenta,
    CambioRol,
    ContrasenaActualizadaResponse,
    EstadoCuenta,
    EstadoCuentaResponse,
    PerfilResponse,
    PerfilUpdate,
    RecuperacionResponse,
    ReenvioResponse,
    RolResponse,
    SolicitudReenvio,
    SolicitudRecuperacion,
    UsuarioCreate,
    UsuarioResponse,
)
from app.repository.codigo_recuperacion_repository import codigo_recuperacion_repository
from app.repository.token_verificacion_repository import token_verificacion_repository
from app.repository.usuario_repository import usuario_repository
from app.service.almacenamiento_service import crear_almacenamiento
from app.service.correo_service import crear_servicio_correo
from app.service.estado_cuenta_service import EstadoCuentaService
from app.service.perfil_usuario_service import PerfilUsuarioService
from app.service import seguridad_service
from app.service.recuperacion_contrasena_service import (
    MENSAJE_CODIGO_INVALIDO,
    RecuperacionContrasenaService,
)
from app.service.rol_usuario_service import RolUsuarioService
from app.service.usuario_service import UsuarioService

router = APIRouter(prefix="/api/v1")


def _entero_env(nombre: str, por_defecto: int) -> int:
    try:
        return int(os.getenv(nombre, por_defecto))
    except ValueError:
        return por_defecto


correo = crear_servicio_correo()

servicio = UsuarioService(
    usuario_repository,
    token_verificacion_repository,
    correo,
    os.getenv("PUBLIC_BASE_URL", "http://localhost:8000"),
    vigencia_horas=_entero_env("TOKEN_VERIFICACION_HORAS", 24),
)

servicio_recuperacion = RecuperacionContrasenaService(
    usuario_repository,
    codigo_recuperacion_repository,
    correo,
)

servicio_perfil = PerfilUsuarioService(usuario_repository, crear_almacenamiento())

servicio_estado = EstadoCuentaService(usuario_repository, correo)

servicio_roles = RolUsuarioService(usuario_repository)
servicio_roles.sembrar_administrador_plataforma(
    os.getenv("ADMIN_PLATAFORMA_CORREO", "").strip() or "admin@estetikaelora.com",
    os.getenv("ADMIN_PLATAFORMA_CONTRASENA", "").strip() or seguridad_service.generar_token(),
)
servicio_roles.sembrar_administrador_empresa(
    os.getenv("ADMIN_EMPRESA_CORREO", "").strip() or "administracion@eloraspa.com",
    os.getenv("ADMIN_EMPRESA_CONTRASENA", "").strip() or seguridad_service.generar_token(),
)


def _error(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


_ERROR_503 = _error(
    "No hay conexión con el servicio de correo (API-E03)",
    "No fue posible enviar el correo en este momento. Intente más tarde",
    {},
)


@router.post(
    "/usuarios/registro",
    tags=["Usuarios (HU-01)"],
    status_code=status.HTTP_201_CREATED,
    response_model=RespuestaApi[UsuarioResponse],
    responses={
        400: _error(
            "Algún dato no tiene formato válido o la contraseña no cumple RN-02",
            "La contraseña debe tener mínimo 8 caracteres, una letra mayúscula y un número",
            {"contrasena": "clave"},
        ),
        409: _error(
            "El correo ya está registrado (RN-01)",
            "El correo ya se encuentra registrado",
            {"correo": "laura.gomez@gmail.com"},
        ),
        503: _ERROR_503,
    },
    summary="Registrarse en la plataforma con verificación por correo",
    description=(
        "Crea una cuenta con rol «usuario» en estado PENDING_VERIFICATION y envía al correo un "
        "enlace de activación que vence en 24 horas (API-E03). El correo debe ser único (RN-01) "
        "y la contraseña tener mínimo 8 caracteres, una mayúscula y un número (RN-02); se guarda "
        "con hash bcrypt. Si el correo no se puede enviar, la cuenta no se crea (503)."
    ),
)
def registrar_usuario(datos: UsuarioCreate):
    try:
        usuario = servicio.registrar(datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Usuario registrado. Revise su correo para activar la cuenta", data=usuario)


@router.get(
    "/usuarios/verificar",
    tags=["Usuarios (HU-01)"],
    response_model=RespuestaApi[UsuarioResponse],
    responses={
        400: _error(
            "El token no existe, ya se usó o venció",
            "El enlace de verificación venció. Solicite uno nuevo",
            {},
        ),
    },
    summary="Activar la cuenta con el enlace del correo",
    description=(
        "Es el enlace que llega al correo. El token identifica la cuenta: si está vigente y no se "
        "ha usado, la cuenta pasa a ACTIVE y ya puede iniciar sesión. Cada token sirve una sola vez."
    ),
)
def verificar_correo(token: str = Query(..., description="Token recibido en el enlace del correo")):
    try:
        usuario = servicio.verificar(token)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Cuenta activada correctamente. Ya puede iniciar sesión", data=usuario)


@router.post(
    "/usuarios/reenviar-verificacion",
    tags=["Usuarios (HU-01)"],
    response_model=RespuestaApi[ReenvioResponse],
    responses={
        400: _error("El correo no tiene un formato válido", "El correo no tiene un formato válido", {"correo": "laura"}),
        404: _error(
            "No hay una cuenta con ese correo",
            "No existe una cuenta registrada con ese correo",
            {"correo": "laura.gomez@gmail.com"},
        ),
        409: _error("La cuenta ya está activada", "La cuenta ya está activada", {"correo": "laura.gomez@gmail.com"}),
        429: _error(
            "Se pidió otro correo hace menos de 60 segundos",
            "Espere antes de solicitar otro correo de verificación",
            {"segundos_restantes": 42},
        ),
        503: _ERROR_503,
    },
    summary="Reenviar el enlace de activación",
    description=(
        "Extra a la HU-01: envía un enlace nuevo a una cuenta en PENDING_VERIFICATION, por si el "
        "correo no llegó o el enlace venció. Los enlaces anteriores dejan de servir. Hay que "
        "esperar 60 segundos entre solicitudes."
    ),
)
def reenviar_verificacion(datos: SolicitudReenvio):
    try:
        resultado = servicio.reenviar_verificacion(datos.correo)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Se envió un nuevo enlace de activación a su correo", data=resultado)


@router.post(
    "/usuarios/recuperar-contrasena",
    tags=["Usuarios (HU-03)"],
    response_model=RespuestaApi[RecuperacionResponse],
    responses={
        400: _error("El correo no tiene un formato válido", "El correo no tiene un formato válido", {"correo": "laura"}),
        503: _ERROR_503,
    },
    summary="Solicitar un código para recuperar la contraseña",
    description=(
        "Envía al correo un código de 6 dígitos de un solo uso que vence en 15 minutos (API-E03). "
        "Solo las cuentas ACTIVE reciben el código, y cada solicitud nueva deja sin efecto los "
        "códigos anteriores. Para no revelar qué correos están registrados, la respuesta es la "
        "misma exista o no la cuenta; si se pide otro código antes de 60 segundos no se envía "
        "nada. Si el correo no se puede enviar, el código no se guarda (503)."
    ),
)
def solicitar_codigo_recuperacion(datos: SolicitudRecuperacion):
    try:
        resultado = servicio_recuperacion.solicitar_codigo(datos.correo)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(
        message="Si el correo está registrado, recibirá un código para restablecer la contraseña",
        data=resultado,
    )


@router.put(
    "/usuarios/recuperar-contrasena",
    tags=["Usuarios (HU-03)"],
    response_model=RespuestaApi[ContrasenaActualizadaResponse],
    responses={
        400: _error(
            "El código no existe, ya se usó, venció o se superaron los 5 intentos; o la contraseña no cumple RN-02",
            MENSAJE_CODIGO_INVALIDO,
            {"correo": "laura.gomez@gmail.com"},
        ),
    },
    summary="Cambiar la contraseña con el código del correo",
    description=(
        "Recibe el correo, el código de 6 dígitos y la contraseña nueva, que debe tener mínimo "
        "8 caracteres, una mayúscula y un número (RN-02). Solo sirve el último código enviado, "
        "dentro de sus 15 minutos y una sola vez; al quinto código erróneo queda invalidado. "
        "La contraseña se guarda con hash bcrypt y se quita el bloqueo por intentos fallidos "
        "del login (RN-03)."
    ),
)
def cambiar_contrasena(datos: CambioContrasena):
    try:
        resultado = servicio_recuperacion.cambiar_contrasena(datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Contraseña actualizada correctamente", data=resultado)


def _leer_foto(archivo: UploadFile | None) -> ArchivoImagen | None:
    """Pasa la foto subida a un objeto del dominio; lee como máximo 5 MB + 1 byte."""
    if archivo is None or not archivo.filename:
        return None
    return ArchivoImagen(
        nombre=archivo.filename,
        tipo_contenido=archivo.content_type or "",
        contenido=archivo.file.read(TAMANO_MAXIMO_BYTES + 1),
    )


@router.put(
    "/usuarios/{usuario_id}/perfil",
    tags=["Usuarios (HU-04)"],
    response_model=RespuestaApi[PerfilResponse],
    responses={
        400: _error(
            "Algún dato no es válido, se intentó cambiar el correo o no se envió ningún dato",
            "El teléfono debe tener 10 dígitos",
            {"telefono": "30098"},
        ),
        401: ERROR_401,
        403: error_403(
            "El token es de otro usuario o la cuenta está suspendida",
            data={"usuario_id": 126},
        ),
        404: _error("El usuario no existe", "El usuario no existe", {"usuario_id": 130}),
        503: _error(
            "El almacenamiento de imágenes no está disponible (API-E05)",
            "El almacenamiento de imágenes no está disponible",
            {"usuario_id": 125},
        ),
    },
    summary="Editar los datos del perfil de usuario",
    description=(
        "Edición parcial del perfil: solo se cambian los datos enviados (teléfono de 10 dígitos, "
        "ciudad y foto). La foto (JPG, PNG o WEBP, máximo 5 MB) se guarda en el almacenamiento "
        "(API-E05) y reemplaza a la anterior. El correo no se puede cambiar desde aquí: si se "
        "envía uno distinto al actual se responde 400. Exige el token del mismo usuario: con "
        "el token de otra cuenta responde 403."
    ),
)
def editar_perfil(
    usuario_id: int,
    telefono: str | None = Form(None, description="10 dígitos", examples=["3009876543"]),
    ciudad: str | None = Form(None, examples=["Bucaramanga"]),
    correo: str | None = Form(None, description="No modificable: solo se compara con el actual"),
    foto: UploadFile | None = File(None, description="Opcional: reemplaza la foto actual"),
    usuario: dict = Depends(usuario_actual),
):
    try:
        autorizacion.verificar_mismo_usuario(usuario, usuario_id)
    except ErrorDominio as error:
        raise a_http(error) from error
    try:
        datos = PerfilUpdate(telefono=telefono, ciudad=ciudad, correo=correo)
    except ValidationError as error:
        raise error_validacion(error.errors()) from error
    try:
        perfil = servicio_perfil.actualizar_perfil(usuario_id, datos, _leer_foto(foto))
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Perfil actualizado correctamente", data=perfil)


@router.patch(
    "/usuarios/{usuario_id}/estado",
    tags=["Usuarios (HU-07)"],
    response_model=RespuestaApi[EstadoCuentaResponse],
    responses={
        400: _error(
            "Falta el motivo al suspender o la acción no es válida",
            MENSAJE_MOTIVO_OBLIGATORIO,
            {"usuario_id": 133},
        ),
        401: ERROR_401,
        403: error_403("Quien llama no es un administrador de la plataforma activo"),
        404: _error("El usuario no existe", "El usuario no existe", {"usuario_id": 133}),
        409: _error(
            "La cuenta ya está en el estado pedido o aún no ha sido activada",
            "La cuenta ya se encuentra suspendida",
            {"usuario_id": 133, "estado": "SUSPENDED"},
        ),
    },
    summary="Suspender o reactivar una cuenta",
    description=(
        "El administrador de la plataforma suspende una cuenta ACTIVE (con motivo obligatorio, "
        "RN-04) o reactiva una SUSPENDED. Una cuenta suspendida no puede iniciar sesión ni crear "
        "reservas ni reseñar (403 en esas rutas). Al suspenderla se invalidan sus sesiones: "
        "los tokens emitidos antes de la suspensión responden 401 aunque la cuenta se "
        "reactive, y el titular debe iniciar sesión de nuevo. El cambio queda en la bitácora de "
        "la cuenta y se avisa al titular por correo (API-E03); si el correo falla, el cambio se "
        "mantiene y se responde notificado = false. Exige el token de un administrador de la "
        "plataforma."
    ),
)
def cambiar_estado_cuenta(
    usuario_id: int, datos: CambioEstadoCuenta, administrador: dict = Depends(solo_administrador_plataforma)
):
    try:
        resultado = servicio_estado.cambiar_estado(usuario_id, datos)
    except ErrorDominio as error:
        raise a_http(error) from error
    mensaje = (
        "Cuenta suspendida correctamente"
        if resultado.estado == EstadoCuenta.SUSPENDED
        else "Cuenta reactivada correctamente"
    )
    return RespuestaApi(message=mensaje, data=resultado)


@router.patch(
    "/usuarios/{usuario_id}/rol",
    tags=["Usuarios (HU-06)"],
    response_model=RespuestaApi[RolResponse],
    responses={
        400: _error(
            "El rol no es uno de los cuatro definidos",
            "El rol no es válido. Use uno de: usuario, administrador_sede, administrador_empresa, administrador_plataforma",
            {"rol": "superadmin"},
        ),
        401: ERROR_401,
        403: _error(
            "Quien hace el cambio no es un administrador de la plataforma activo",
            MENSAJE_SIN_PERMISOS,
            {"usuario_id": 125, "rol": "usuario"},
        ),
        404: _error("El usuario no existe", "El usuario no existe", {"usuario_id": 140}),
        409: _error(
            "El usuario ya tiene ese rol o el administrador intenta cambiar su propio rol",
            "El usuario ya tiene el rol administrador_empresa",
            {"usuario_id": 140, "rol": "administrador_empresa"},
        ),
    },
    summary="Gestionar los roles y permisos de los usuarios",
    description=(
        "Asigna uno de los cuatro roles (usuario, administrador_sede, administrador_empresa, "
        "administrador_plataforma). Solo un administrador de la plataforma con la cuenta activa "
        "puede hacerlo: se identifica con su token y queda como modificado_por. Un administrador "
        "no puede cambiar su propio rol. Cada cambio queda en la bitácora de auditoría de la "
        "cuenta con quién lo hizo y cuándo. El rol administrador_sede se puede asignar, pero sus "
        "funciones quedan fuera de alcance: las cubre el administrador de empresa. Para pruebas "
        "existe el administrador de la plataforma con usuario_id 1."
    ),
)
def cambiar_rol(usuario_id: int, datos: CambioRol, administrador: dict = Depends(solo_administrador_plataforma)):
    try:
        resultado = servicio_roles.cambiar_rol(usuario_id, datos, administrador["usuario_id"])
    except ErrorDominio as error:
        raise a_http(error) from error
    return RespuestaApi(message="Rol actualizado correctamente", data=resultado)

"""Dominio de Usuario (HU-01, HU-03, HU-04, HU-06, HU-07): schemas de entrada y salida, estados, roles y reglas.

Reglas de negocio:
- RN-01: el correo es único en la plataforma (se valida en el servicio).
- RN-02: la contraseña tiene mínimo 8 caracteres, una mayúscula y un número.
- HU-03: el código de recuperación tiene 6 dígitos, vence a los 15 minutos, sirve una sola
  vez y se invalida tras 5 intentos fallidos.
- HU-04: el perfil solo cambia teléfono, ciudad y foto; el correo no se puede modificar.
- HU-07 · RN-04: suspender exige un motivo; solo una cuenta ACTIVE se suspende y solo una
  SUSPENDED se reactiva.
- HU-06: el rol debe ser uno de los cuatro definidos y solo lo cambia un administrador de
  la plataforma. «administrador_sede» es un valor válido, pero sus funciones quedan fuera de
  alcance: las cubre el administrador de empresa.
"""

import re
from datetime import datetime
from enum import Enum

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, field_validator

from app.domain.validaciones import limpiar_texto, validar_telefono


class EstadoCuenta(str, Enum):
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"


class Rol(str, Enum):
    """Roles de la plataforma (Parcial 1, PRO-06).

    Los valores siguen el contrato JSON de las HU ("rol": "usuario", "administrador_empresa").
    """

    USUARIO = "usuario"
    ADMINISTRADOR_SEDE = "administrador_sede"
    ADMINISTRADOR_EMPRESA = "administrador_empresa"
    ADMINISTRADOR_PLATAFORMA = "administrador_plataforma"


CONTRASENA_LONGITUD_MINIMA = 8
CONTRASENA_LONGITUD_MAXIMA = 64
DIGITOS_CODIGO_RECUPERACION = 6
MINUTOS_VIGENCIA_CODIGO_RECUPERACION = 15
MAXIMO_INTENTOS_CODIGO_RECUPERACION = 5
MENSAJE_POLITICA_CONTRASENA = (
    "La contraseña debe tener mínimo 8 caracteres, una letra mayúscula y un número"
)


def validar_contrasena(valor: str) -> str:
    """RN-02: mínimo 8 caracteres, una mayúscula y un número. No se recortan espacios."""
    if (
        len(valor) < CONTRASENA_LONGITUD_MINIMA
        or not re.search(r"[A-ZÁÉÍÓÚÑ]", valor)
        or not re.search(r"\d", valor)
    ):
        raise ValueError(MENSAJE_POLITICA_CONTRASENA)
    if len(valor) > CONTRASENA_LONGITUD_MAXIMA:
        raise ValueError(f"La contraseña no puede superar {CONTRASENA_LONGITUD_MAXIMA} caracteres")
    return valor


def normalizar_correo(valor: str) -> str:
    """Valida el formato del correo y lo devuelve en minúsculas (RN-01 compara sin mayúsculas)."""
    try:
        resultado = validate_email(valor.strip(), check_deliverability=False)
    except EmailNotValidError as error:
        raise ValueError("El correo no tiene un formato válido") from error
    return resultado.normalized.lower()


class UsuarioCreate(BaseModel):
    """Datos para registrarse. El rol no se recibe: todo registro queda como «usuario»."""

    nombre: str
    correo: str
    telefono: str
    contrasena: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "nombre": "Laura Gómez",
                "correo": "laura.gomez@gmail.com",
                "telefono": "3157784512",
                "contrasena": "Clave2026",
            }
        }
    )

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return limpiar_texto(valor, "nombre", 3, 100)

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return normalizar_correo(valor)

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str) -> str:
        return validar_telefono(valor)

    @field_validator("contrasena")
    @classmethod
    def validar_contrasena(cls, valor: str) -> str:
        return validar_contrasena(valor)


class SolicitudReenvio(BaseModel):
    """Correo de la cuenta pendiente a la que se le reenvía el enlace de activación."""

    correo: str

    model_config = ConfigDict(json_schema_extra={"example": {"correo": "laura.gomez@gmail.com"}})

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return normalizar_correo(valor)


class UsuarioResponse(BaseModel):
    """Usuario tal como se devuelve al cliente. Nunca incluye la contraseña."""

    usuario_id: int
    nombre: str
    correo: str
    telefono: str
    estado: EstadoCuenta

    model_config = ConfigDict(from_attributes=True)


class ReenvioResponse(BaseModel):
    correo: str
    vigencia_horas: int


class SolicitudRecuperacion(BaseModel):
    """Correo de la cuenta que olvidó la contraseña (HU-03)."""

    correo: str

    model_config = ConfigDict(json_schema_extra={"example": {"correo": "laura.gomez@gmail.com"}})

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return normalizar_correo(valor)


class CambioContrasena(BaseModel):
    """Código recibido en el correo y contraseña nueva, que debe cumplir RN-02 (HU-03)."""

    correo: str
    codigo: str
    nueva_contrasena: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "correo": "laura.gomez@gmail.com",
                "codigo": "482913",
                "nueva_contrasena": "NuevaClave2026",
            }
        }
    )

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return normalizar_correo(valor)

    @field_validator("codigo")
    @classmethod
    def limpiar_codigo(cls, valor: str) -> str:
        return valor.strip()

    @field_validator("nueva_contrasena")
    @classmethod
    def validar_nueva_contrasena(cls, valor: str) -> str:
        return validar_contrasena(valor)


class RecuperacionResponse(BaseModel):
    correo: str
    vigencia_minutos: int


class ContrasenaActualizadaResponse(BaseModel):
    correo: str
    fecha_cambio: datetime


class PerfilUpdate(BaseModel):
    """Datos del perfil que el usuario puede cambiar (HU-04). La foto llega aparte, como archivo.

    `correo` no se modifica: solo se recibe para compararlo con el actual y rechazar el cambio.
    """

    telefono: str | None = None
    ciudad: str | None = None
    correo: str | None = None

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str | None) -> str | None:
        return None if valor is None else validar_telefono(valor)

    @field_validator("ciudad")
    @classmethod
    def validar_ciudad(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "ciudad", 2, 60)

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str | None) -> str | None:
        return None if valor is None or not valor.strip() else normalizar_correo(valor)


class PerfilResponse(BaseModel):
    usuario_id: int
    nombre: str
    telefono: str
    ciudad: str | None = None
    foto_url: str | None = None


class AccionEstadoCuenta(str, Enum):
    SUSPENDER = "suspender"
    REACTIVAR = "reactivar"


MENSAJE_MOTIVO_OBLIGATORIO = "El motivo es obligatorio para suspender una cuenta"


class CambioEstadoCuenta(BaseModel):
    """Acción del administrador de la plataforma sobre una cuenta (HU-07)."""

    accion: AccionEstadoCuenta
    motivo: str | None = None

    model_config = ConfigDict(
        json_schema_extra={"example": {"accion": "suspender", "motivo": "Reservas falsas reiteradas"}}
    )

    @field_validator("motivo")
    @classmethod
    def validar_motivo(cls, valor: str | None) -> str | None:
        if valor is None or not valor.strip():
            return None
        return limpiar_texto(valor, "motivo", 5, 300)


def motivo_obligatorio(accion: AccionEstadoCuenta, motivo: str | None) -> bool:
    """RN-04: al suspender una cuenta hay que dejar el motivo."""
    return accion == AccionEstadoCuenta.SUSPENDER and motivo is None


def estado_destino(accion: AccionEstadoCuenta) -> EstadoCuenta:
    return EstadoCuenta.SUSPENDED if accion == AccionEstadoCuenta.SUSPENDER else EstadoCuenta.ACTIVE


def estado_requerido(accion: AccionEstadoCuenta) -> EstadoCuenta:
    """Estado en el que debe estar la cuenta para aplicar la acción."""
    return EstadoCuenta.ACTIVE if accion == AccionEstadoCuenta.SUSPENDER else EstadoCuenta.SUSPENDED


class EstadoCuentaResponse(BaseModel):
    usuario_id: int
    estado: EstadoCuenta
    motivo: str | None = None
    notificado: bool


ID_ADMINISTRADOR_PLATAFORMA = 1
ID_ADMINISTRADOR_EMPRESA_SEMILLA = 2
MENSAJE_SIN_PERMISOS = "No tiene permisos para realizar esta acción"


class CambioRol(BaseModel):
    """Rol nuevo (HU-06). Quién lo asigna sale del token del administrador de la plataforma."""

    rol: Rol

    model_config = ConfigDict(json_schema_extra={"example": {"rol": "administrador_empresa"}})

    @field_validator("rol", mode="before")
    @classmethod
    def validar_rol(cls, valor: object) -> Rol:
        try:
            return Rol(valor)
        except ValueError:
            permitidos = ", ".join(r.value for r in Rol)
            raise ValueError(f"El rol no es válido. Use uno de: {permitidos}") from None


class RolResponse(BaseModel):
    usuario_id: int
    rol_anterior: Rol
    rol_nuevo: Rol
    modificado_por: int

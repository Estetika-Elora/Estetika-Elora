"""Dominio de Servicio (HU-21, HU-22, HU-23, HU-25, HU-27, HU-36 y HU-37).

Reglas:
- RN-07: solo una empresa aprobada crea, edita o asocia servicios.
- RN-11: la duración de un servicio es múltiplo de 15 minutos y el precio es mayor que cero.
- RN-12: un servicio solo se ofrece en sedes activas de su misma empresa. La lista de sedes
  enviada reemplaza a la anterior y no se quita una sede donde el servicio tiene reservas
  futuras confirmadas (API-I18).
- HU-25: un servicio no se borra, se desactiva; no se desactiva si tiene reservas futuras
  confirmadas (API-I18) y uno inactivo no se puede reservar ni aparece en la búsqueda.
"""

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.domain.estados import EstadoRegistro
from app.domain.validaciones import limpiar_texto

INTERVALO_DURACION_MIN = 15
DURACION_MAXIMA_MIN = 480
MENSAJE_SERVICIO_CON_RESERVAS = "El servicio tiene reservas futuras y no se puede desactivar"
MENSAJE_DURACION = f"La duración debe ser múltiplo de {INTERVALO_DURACION_MIN} minutos"
MENSAJE_PRECIO = "El precio debe ser mayor que cero"


def validar_duracion(valor: int) -> int:
    """RN-11: múltiplo de 15 minutos, entre 15 minutos y 8 horas."""
    if valor <= 0 or valor % INTERVALO_DURACION_MIN != 0:
        raise ValueError(MENSAJE_DURACION)
    if valor > DURACION_MAXIMA_MIN:
        raise ValueError(f"La duración no puede superar {DURACION_MAXIMA_MIN} minutos")
    return valor


def validar_precio(valor: int) -> int:
    if valor <= 0:
        raise ValueError(MENSAJE_PRECIO)
    return valor


def esta_activo(estado: EstadoRegistro) -> bool:
    return estado == EstadoRegistro.ACTIVE


def se_ofrece_en(servicio: dict, sede_id: int) -> bool:
    return sede_id in servicio.get("sedes", [])


class ServicioEstadoUpdate(BaseModel):
    """Nuevo estado del servicio: ACTIVE lo publica e INACTIVE lo retira del catálogo."""

    estado: EstadoRegistro

    model_config = ConfigDict(json_schema_extra={"example": {"estado": "INACTIVE"}})


class ServicioEstadoResponse(BaseModel):
    servicio_id: int
    nombre: str
    estado: EstadoRegistro

    model_config = ConfigDict(
        json_schema_extra={"example": {"servicio_id": 9, "nombre": "Limpieza facial", "estado": "INACTIVE"}}
    )


class ServicioCreate(BaseModel):
    """Datos de un servicio del catálogo de la empresa (HU-21)."""

    nombre: str
    categoria: str
    descripcion: str
    duracion_min: int
    precio: int

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "nombre": "Limpieza facial",
                "categoria": "Facial",
                "descripcion": "Limpieza profunda con extracción y mascarilla",
                "duracion_min": 60,
                "precio": 85000,
            }
        }
    )

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return limpiar_texto(valor, "nombre", 3, 80)

    @field_validator("categoria")
    @classmethod
    def validar_categoria(cls, valor: str) -> str:
        return limpiar_texto(valor, "categoria", 3, 60)

    @field_validator("descripcion")
    @classmethod
    def validar_descripcion(cls, valor: str) -> str:
        return limpiar_texto(valor, "descripcion", 10, 500)

    @field_validator("duracion_min")
    @classmethod
    def validar_duracion_min(cls, valor: int) -> int:
        return validar_duracion(valor)

    @field_validator("precio")
    @classmethod
    def validar_precio_servicio(cls, valor: int) -> int:
        return validar_precio(valor)


class ServicioUpdate(BaseModel):
    """Edición parcial de un servicio (HU-21): solo cambian los campos enviados."""

    nombre: str | None = None
    categoria: str | None = None
    descripcion: str | None = None
    duracion_min: int | None = None
    precio: int | None = None

    model_config = ConfigDict(json_schema_extra={"example": {"precio": 90000}})

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "nombre", 3, 80)

    @field_validator("categoria")
    @classmethod
    def validar_categoria(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "categoria", 3, 60)

    @field_validator("descripcion")
    @classmethod
    def validar_descripcion(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "descripcion", 10, 500)

    @field_validator("duracion_min")
    @classmethod
    def validar_duracion_min(cls, valor: int | None) -> int | None:
        return None if valor is None else validar_duracion(valor)

    @field_validator("precio")
    @classmethod
    def validar_precio_servicio(cls, valor: int | None) -> int | None:
        return None if valor is None else validar_precio(valor)

    @model_validator(mode="after")
    def exigir_algun_campo(self) -> "ServicioUpdate":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Debe enviar al menos un campo para actualizar")
        return self


class ServicioResponse(BaseModel):
    servicio_id: int
    empresa_id: int
    nombre: str
    categoria: str
    descripcion: str
    duracion_min: int
    precio: int
    estado: EstadoRegistro

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "servicio_id": 12,
                "empresa_id": 18,
                "nombre": "Limpieza facial",
                "categoria": "Facial",
                "descripcion": "Limpieza profunda con extracción y mascarilla",
                "duracion_min": 60,
                "precio": 85000,
                "estado": "ACTIVE",
            }
        },
    )


class ServicioSedesUpdate(BaseModel):
    """Sedes donde se ofrece el servicio (HU-22). Reemplaza la lista anterior."""

    sedes: list[int]

    model_config = ConfigDict(json_schema_extra={"example": {"sedes": [41, 45]}})

    @field_validator("sedes")
    @classmethod
    def validar_sedes(cls, valor: list[int]) -> list[int]:
        if not valor:
            raise ValueError("Debe indicar al menos una sede")
        if len(set(valor)) != len(valor):
            raise ValueError("La lista de sedes tiene sedes repetidas")
        return valor


class SedeAsociada(BaseModel):
    sede_id: int
    nombre: str


class ServicioSedesResponse(BaseModel):
    servicio_id: int
    nombre: str
    sedes: list[SedeAsociada]

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "servicio_id": 9,
                "nombre": "Limpieza facial",
                "sedes": [{"sede_id": 41, "nombre": "Sede Cabecera"}, {"sede_id": 45, "nombre": "Sede Cañaveral"}],
            }
        }
    )

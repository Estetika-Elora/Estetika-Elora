"""Dominio de Sede (HU-16, HU-20, HU-29): schemas de entrada y salida con sus validaciones.

HU-29: el detalle público de la sede muestra solo las reseñas visibles (las ocultas por
moderación no aparecen) y las 5 más recientes; el promedio se calcula con todas las visibles.
"""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.domain.estados import EstadoRegistro
from app.domain.resena import calcular_promedio
from app.domain.validaciones import limpiar_texto
from app.domain.validaciones import validar_telefono as _validar_telefono


class SedeCreate(BaseModel):
    """Datos para registrar una sede."""

    nombre: str
    ciudad: str
    direccion: str
    telefono: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "nombre": "Sede Cabecera",
                "ciudad": "Bucaramanga",
                "direccion": "Carrera 33 # 48-20",
                "telefono": "6076345120",
            }
        }
    )

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return limpiar_texto(valor, "nombre", 3, 100)

    @field_validator("ciudad")
    @classmethod
    def validar_ciudad(cls, valor: str) -> str:
        return limpiar_texto(valor, "ciudad", 2, 60)

    @field_validator("direccion")
    @classmethod
    def validar_direccion(cls, valor: str) -> str:
        return limpiar_texto(valor, "direccion", 5, 150)

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str) -> str:
        return _validar_telefono(valor)


class SedeUpdate(BaseModel):
    """Datos para editar una sede. Todos son opcionales, pero se exige al menos uno."""

    nombre: str | None = None
    ciudad: str | None = None
    direccion: str | None = None
    telefono: str | None = None

    model_config = ConfigDict(json_schema_extra={"example": {"telefono": "6076345199"}})

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "nombre", 3, 100)

    @field_validator("ciudad")
    @classmethod
    def validar_ciudad(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "ciudad", 2, 60)

    @field_validator("direccion")
    @classmethod
    def validar_direccion(cls, valor: str | None) -> str | None:
        return None if valor is None else limpiar_texto(valor, "direccion", 5, 150)

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str | None) -> str | None:
        return None if valor is None else _validar_telefono(valor)

    @model_validator(mode="after")
    def exigir_algun_campo(self) -> "SedeUpdate":
        if not self.model_dump(exclude_none=True):
            raise ValueError("Debe enviar al menos un campo para actualizar")
        return self


class SedeResponse(BaseModel):
    """Sede tal como se devuelve al cliente."""

    sede_id: int
    empresa_id: int
    nombre: str
    ciudad: str
    direccion: str
    telefono: str
    latitud: float
    longitud: float
    estado: EstadoRegistro

    model_config = ConfigDict(from_attributes=True)


class SedeEstadoUpdate(BaseModel):
    """Nuevo estado de la sede: ACTIVE la publica para reservar e INACTIVE la retira."""

    estado: EstadoRegistro

    model_config = ConfigDict(json_schema_extra={"example": {"estado": "INACTIVE"}})


class SedeEstadoResponse(BaseModel):
    """Resultado de activar o desactivar una sede."""

    sede_id: int
    estado: EstadoRegistro
    reservas_futuras: int


MAXIMO_RESENAS_DETALLE = 5


class ServicioSede(BaseModel):
    servicio_id: int
    nombre: str
    precio: int
    duracion_min: int


class ResenaResumen(BaseModel):
    calificacion: int
    comentario: str


class SedeDetalleResponse(BaseModel):
    """Detalle consolidado de una sede activa para quien busca dónde reservar (HU-29)."""

    sede_id: int
    nombre: str
    empresa: str
    direccion: str
    telefono: str
    servicios: list[ServicioSede]
    politica_cancelacion_horas: int
    calificacion_promedio: float | None = None
    ultimas_resenas: list[ResenaResumen]

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "sede_id": 41,
                "nombre": "Sede Cabecera",
                "empresa": "Spa Bella Piel S.A.S.",
                "direccion": "Carrera 33 # 48-20, Bucaramanga",
                "telefono": "6076345120",
                "servicios": [
                    {"servicio_id": 9, "nombre": "Limpieza facial", "precio": 85000, "duracion_min": 60}
                ],
                "politica_cancelacion_horas": 24,
                "calificacion_promedio": 4.6,
                "ultimas_resenas": [{"calificacion": 5, "comentario": "Muy buena atencion"}],
            }
        }
    )


def direccion_completa(sede: dict) -> str:
    return f"{sede['direccion']}, {sede['ciudad']}"


def resumir_resenas(resenas: list[dict]) -> tuple[float | None, list[ResenaResumen]]:
    """Promedio de las reseñas visibles y las más recientes, de la última a la primera."""
    visibles = [r for r in resenas if r.get("visible", True)]
    if not visibles:
        return None, []
    promedio = calcular_promedio(visibles)
    recientes = sorted(
        visibles, key=lambda r: r.get("fecha") or datetime.min.replace(tzinfo=timezone.utc), reverse=True
    )
    return promedio, [
        ResenaResumen(calificacion=r["calificacion"], comentario=r["comentario"])
        for r in recientes[:MAXIMO_RESENAS_DETALLE]
    ]

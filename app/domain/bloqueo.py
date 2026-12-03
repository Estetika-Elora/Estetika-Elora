"""Dominio de los bloqueos de agenda de una sede (HU-24): festivos, mantenimiento, etc.

Reglas:
- RN-13: en un rango bloqueado no se generan horarios disponibles ni se puede reservar.
- La hora inicial es menor que la final, en formato HH:MM y en intervalos de 15 minutos.
- La fecha no puede ser anterior a hoy.
- No se bloquea un rango que se cruce con reservas confirmadas (API-I18).
- El motivo es obligatorio, de 3 a 200 caracteres.
"""

from datetime import date

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.domain.disponibilidad import leer_fecha
from app.domain.errores import DatosInvalidos
from app.domain.horario import a_minutos, validar_hora
from app.domain.validaciones import limpiar_texto

MENSAJE_RANGO_CON_RESERVAS = "El rango tiene reservas confirmadas y no se puede bloquear"


class BloqueoCreate(BaseModel):
    fecha: date
    hora_inicio: str
    hora_fin: str
    motivo: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"fecha": "2026-12-08", "hora_inicio": "08:00", "hora_fin": "18:00", "motivo": "Festivo"}
        }
    )

    @field_validator("fecha", mode="before")
    @classmethod
    def validar_formato_fecha(cls, valor: object) -> date:
        return leer_fecha(valor)

    @field_validator("hora_inicio", "hora_fin")
    @classmethod
    def validar_formato_hora(cls, valor: str) -> str:
        return validar_hora(valor)

    @field_validator("motivo")
    @classmethod
    def validar_motivo(cls, valor: str) -> str:
        return limpiar_texto(valor, "motivo", 3, 200)

    @model_validator(mode="after")
    def inicio_menor_que_fin(self) -> "BloqueoCreate":
        if a_minutos(self.hora_inicio) >= a_minutos(self.hora_fin):
            raise ValueError("La hora inicial debe ser menor que la hora final")
        return self


class BloqueoResponse(BaseModel):
    bloqueo_id: int
    sede_id: int
    fecha: date
    hora_inicio: str
    hora_fin: str
    motivo: str

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "bloqueo_id": 31,
                "sede_id": 41,
                "fecha": "2026-12-08",
                "hora_inicio": "08:00",
                "hora_fin": "18:00",
                "motivo": "Festivo",
            }
        },
    )


def verificar_fecha_bloqueo(fecha: date, hoy: date) -> None:
    if fecha < hoy:
        raise DatosInvalidos("No se puede bloquear una fecha pasada", {"fecha": fecha.isoformat()})


def se_cruzan(inicio_a: int, fin_a: int, inicio_b: int, fin_b: int) -> bool:
    """Dos intervalos en minutos se cruzan si uno empieza antes de que el otro termine."""
    return inicio_a < fin_b and inicio_b < fin_a


def intervalo(bloqueo: dict) -> tuple[date, int, int]:
    """Bloqueo como intervalo (fecha, inicio, fin) en minutos, el formato que usa HU-23."""
    return bloqueo["fecha"], a_minutos(bloqueo["hora_inicio"]), a_minutos(bloqueo["hora_fin"])

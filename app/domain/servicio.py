"""Dominio de Servicio (HU-23, HU-25, HU-27, HU-36 y HU-37).

La creación y edición de servicios corresponde a HU-21 y su asociación a sedes a HU-22;
aquí está lo que necesitan los horarios, las reservas, la búsqueda y el cambio de estado.

Reglas:
- RN-11: la duración de un servicio es múltiplo de 15 minutos.
- RN-12: un servicio solo se ofrece en sedes de su misma empresa.
- HU-25: un servicio no se borra, se desactiva; no se desactiva si tiene reservas futuras
  confirmadas (API-I18) y uno inactivo no se puede reservar ni aparece en la búsqueda.
"""

from pydantic import BaseModel, ConfigDict

from app.domain.estados import EstadoRegistro

MENSAJE_SERVICIO_CON_RESERVAS = "El servicio tiene reservas futuras y no se puede desactivar"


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

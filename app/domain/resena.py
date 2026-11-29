"""Dominio de Reseña (MOD-07 · HU-46): calificar y comentar un servicio ya recibido.

Reglas:
- RN-31: solo se reseña una reserva COMPLETED del propio usuario.
- RN-32: la calificación es un número entero entre 1 y 5.
- RN-33: solo hay una reseña por reserva.
- RN-04: una cuenta suspendida no puede publicar reseñas.
- RN-35: el promedio de la sede se calcula solo con las reseñas visibles.
- El comentario es opcional y tiene máximo 500 caracteres.
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.errores import OperacionNoPermitida, PrecondicionNoCumplida
from app.domain.reserva import EstadoReserva
from app.domain.usuario import EstadoCuenta

CALIFICACION_MINIMA = 1
CALIFICACION_MAXIMA = 5
COMENTARIO_LONGITUD_MAXIMA = 500
MENSAJE_RESENA_DUPLICADA = "Ya existe una reseña para esta reserva"
MENSAJE_CALIFICACION = f"La calificación debe ser un número entero entre {CALIFICACION_MINIMA} y {CALIFICACION_MAXIMA}"


class ResenaCreate(BaseModel):
    """Reseña de una reserva. El `usuario_id` llega en el body mientras las rutas no validen el JWT."""

    reserva_id: int
    usuario_id: int
    calificacion: int
    comentario: str | None = Field(default=None, validate_default=True)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "reserva_id": 1050,
                "usuario_id": 125,
                "calificacion": 5,
                "comentario": "Muy buena atencion y el lugar es muy limpio",
            }
        }
    )

    @field_validator("calificacion", mode="before")
    @classmethod
    def validar_calificacion(cls, valor: object) -> int:
        if isinstance(valor, bool) or not isinstance(valor, int):
            raise ValueError(MENSAJE_CALIFICACION)
        if not CALIFICACION_MINIMA <= valor <= CALIFICACION_MAXIMA:
            raise ValueError(MENSAJE_CALIFICACION)
        return valor

    @field_validator("comentario")
    @classmethod
    def validar_comentario(cls, valor: str | None) -> str:
        limpio = " ".join((valor or "").split())
        if len(limpio) > COMENTARIO_LONGITUD_MAXIMA:
            raise ValueError(f"El comentario no puede superar {COMENTARIO_LONGITUD_MAXIMA} caracteres")
        return limpio


class ResenaResponse(BaseModel):
    resena_id: int
    reserva_id: int
    sede_id: int
    calificacion: int
    comentario: str
    calificacion_promedio_sede: float | None


def verificar_puede_resenar(reserva: dict, usuario: dict, usuario_id: int) -> None:
    """RN-31 y RN-04: la reserva es del usuario, su cuenta no está suspendida y la cita se completó."""
    data = {"reserva_id": reserva["reserva_id"]}
    if reserva["usuario_id"] != usuario_id:
        raise OperacionNoPermitida("Solo puede reseñar sus propias reservas", data)
    if usuario["estado"] == EstadoCuenta.SUSPENDED:
        raise OperacionNoPermitida("Su cuenta está suspendida, no puede publicar reseñas", data)
    if reserva["estado"] != EstadoReserva.COMPLETED:
        raise PrecondicionNoCumplida(
            "Solo se puede reseñar una reserva completada",
            {**data, "estado": EstadoReserva(reserva["estado"]).value},
        )


def calcular_promedio(resenas: list[dict]) -> float | None:
    """RN-35: promedio con un decimal de las reseñas visibles; None si no hay ninguna."""
    visibles = [r["calificacion"] for r in resenas if r.get("visible", True)]
    if not visibles:
        return None
    return round(sum(visibles) / len(visibles), 1)

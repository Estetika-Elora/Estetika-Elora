"""Dominio de Reseña (MOD-07): calificar y comentar un servicio ya recibido (HU-46), responder
una reseña (HU-47), calificación promedio de la sede (HU-49) y consultar las reseñas de una
sede (HU-50).

Reglas:
- RN-31: solo se reseña una reserva COMPLETED del propio usuario.
- RN-32: la calificación es un número entero entre 1 y 5.
- RN-33: solo hay una reseña por reserva y una respuesta por reseña.
- HU-47: solo la empresa dueña de la sede responde la reseña; la respuesta tiene de 2 a 500
  caracteres y se publica junto a la reseña.
- RN-04: una cuenta suspendida no puede publicar reseñas.
- RN-35: el promedio de la sede (con un decimal) y su total se calculan solo con las reseñas
  visibles, y se recalculan cada vez que cambian las reseñas de la sede (HU-49).
- RN-34: una reseña oculta por moderación no se muestra al público.
- El comentario es opcional y tiene máximo 500 caracteres.
- HU-50: las reseñas de una sede se ordenan por más recientes o mejor calificadas y se
  entregan de a 10 por página. Otro orden se rechaza indicando los valores permitidos.
"""

from datetime import date, datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.errores import DatosInvalidos, OperacionNoPermitida, PrecondicionNoCumplida, RecursoDuplicado
from app.domain.reserva import EstadoReserva
from app.domain.usuario import EstadoCuenta
from app.domain.validaciones import limpiar_texto

CALIFICACION_MINIMA = 1
CALIFICACION_MAXIMA = 5
COMENTARIO_LONGITUD_MAXIMA = 500
MENSAJE_RESENA_DUPLICADA = "Ya existe una reseña para esta reserva"
RESENAS_POR_PAGINA = 10
MENSAJE_RESENAS_SEDE = "Consulta de reseñas exitosa"
MENSAJE_SIN_RESENAS = "La sede no tiene reseñas para mostrar en esta página"
MENSAJE_ORDEN_INVALIDO = "El parámetro orden no es válido. Use recientes o calificacion"
MENSAJE_RESENA_CON_RESPUESTA = "Esta reseña ya tiene una respuesta"
MENSAJE_RESENA_OTRA_EMPRESA = "Solo puede responder reseñas de las sedes de su empresa"
MENSAJE_CALIFICACION_SEDE = "Consulta de calificación exitosa"
MENSAJE_SEDE_SIN_RESENAS = "La sede todavía no tiene reseñas"
MENSAJE_CALIFICACION = f"La calificación debe ser un número entero entre {CALIFICACION_MINIMA} y {CALIFICACION_MAXIMA}"


class ResenaCreate(BaseModel):
    """Reseña de una reserva. El usuario sale del token."""

    reserva_id: int
    calificacion: int
    comentario: str | None = Field(default=None, validate_default=True)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "reserva_id": 1050,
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


def verificar_puede_responder(resena: dict, empresa_de_la_sede: int, empresas_del_usuario: set[int]) -> None:
    """HU-47 y RN-33: la reseña es de una sede de la empresa que responde y no tiene respuesta."""
    data = {"resena_id": resena["resena_id"]}
    if empresa_de_la_sede not in empresas_del_usuario:
        raise OperacionNoPermitida(MENSAJE_RESENA_OTRA_EMPRESA, data)
    if resena.get("respuesta"):
        raise RecursoDuplicado(MENSAJE_RESENA_CON_RESPUESTA, data)


def total_visibles(resenas: list[dict]) -> int:
    return sum(1 for r in resenas if r.get("visible", True))


def calcular_promedio(resenas: list[dict]) -> float | None:
    """RN-35: promedio con un decimal de las reseñas visibles; None si no hay ninguna."""
    visibles = [r["calificacion"] for r in resenas if r.get("visible", True)]
    if not visibles:
        return None
    return round(sum(visibles) / len(visibles), 1)


class OrdenResenas(str, Enum):
    RECIENTES = "recientes"
    CALIFICACION = "calificacion"


class ResenaPublica(BaseModel):
    resena_id: int
    calificacion: int
    comentario: str
    fecha: date
    respuesta: str | None = None


def leer_orden(valor: str) -> OrdenResenas:
    """HU-50: el orden solo puede ser recientes o calificacion."""
    try:
        return OrdenResenas(valor.strip().lower())
    except ValueError:
        raise DatosInvalidos(MENSAJE_ORDEN_INVALIDO, {"orden": valor}) from None


class ResenasSedeResponse(BaseModel):
    sede_id: int
    pagina: int
    total: int
    resenas: list[ResenaPublica]

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "sede_id": 41,
                "pagina": 1,
                "total": 28,
                "resenas": [
                    {
                        "resena_id": 415,
                        "calificacion": 5,
                        "comentario": "Muy buena atencion y el lugar es muy limpio",
                        "fecha": "2026-11-05",
                        "respuesta": "Gracias Laura, te esperamos pronto",
                    }
                ],
            }
        }
    )


def _momento(resena: dict) -> datetime:
    return resena.get("fecha") or datetime.min.replace(tzinfo=timezone.utc)


def ordenar_y_paginar(resenas: list[dict], orden: OrdenResenas, pagina: int) -> tuple[int, list[dict]]:
    """RN-34 y HU-50: deja las visibles, las ordena y devuelve el total y la página pedida."""
    visibles = [r for r in resenas if r.get("visible", True)]
    if orden == OrdenResenas.CALIFICACION:
        visibles.sort(key=lambda r: (r["calificacion"], _momento(r)), reverse=True)
    else:
        visibles.sort(key=_momento, reverse=True)
    inicio = (pagina - 1) * RESENAS_POR_PAGINA
    return len(visibles), visibles[inicio : inicio + RESENAS_POR_PAGINA]




class RespuestaCreate(BaseModel):
    """Respuesta pública de la empresa a una reseña (HU-47).

    La empresa que responde es la del administrador del token y debe ser la dueña de la sede
    reseñada.
    """

    respuesta: str

    model_config = ConfigDict(json_schema_extra={"example": {"respuesta": "Gracias Laura, te esperamos pronto"}})

    @field_validator("respuesta")
    @classmethod
    def validar_respuesta(cls, valor: str) -> str:
        return limpiar_texto(valor, "respuesta", 2, COMENTARIO_LONGITUD_MAXIMA)


class RespuestaResponse(BaseModel):
    resena_id: int
    respuesta: str
    fecha_respuesta: datetime

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "resena_id": 415,
                "respuesta": "Gracias Laura, te esperamos pronto",
                "fecha_respuesta": "2026-11-06T09:30:00Z",
            }
        }
    )


class CalificacionSedeResponse(BaseModel):
    sede_id: int
    calificacion_promedio: float
    total_resenas: int

    model_config = ConfigDict(
        json_schema_extra={"example": {"sede_id": 41, "calificacion_promedio": 4.6, "total_resenas": 28}}
    )

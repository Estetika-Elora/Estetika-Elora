"""Dominio de la búsqueda de sedes (MOD-03 · SUB-06): búsqueda por ciudad, categoría y texto
(HU-26) y filtros y orden (HU-27).

Reglas:
- RN-14: solo aparecen sedes activas de empresas aprobadas que ofrezcan algún servicio activo.
- HU-26: la ciudad es obligatoria; la categoría y el texto son opcionales.
- La ciudad, la categoría y el texto se comparan sin distinguir mayúsculas ni tildes.
- El texto busca en el nombre de la sede, en la razón social de la empresa y en el nombre y
  la descripción de los servicios. Si coincide con la sede o la empresa cuentan todos sus
  servicios; si no, solo los servicios donde aparece.
- Una sede entra si tiene algún servicio activo que cumpla la categoría, el texto y el rango
  de precio; `precio_desde` y `servicio` son los de el más barato de ellos.
- Los rangos se validan: precio_min no puede ser mayor que precio_max, los precios no son
  negativos y la calificación mínima va de 1 a 5.
- `fecha` deja solo las sedes que atienden ese día de la semana; no puede ser una fecha pasada.
- El orden por distancia necesita la ubicación del usuario (lat, lng) y usa las coordenadas
  de la sede que se obtuvieron del servicio de mapas al registrarla (API-E04).
- Los resultados se entregan de a 10 por página.
"""

import math
import unicodedata
from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.domain.disponibilidad import MENSAJE_FORMATO_FECHA, leer_fecha
from app.domain.errores import DatosInvalidos
from app.domain.horario import ORDEN_DIAS

RESULTADOS_POR_PAGINA = 10
CALIFICACION_MINIMA = 1
CALIFICACION_MAXIMA = 5
RADIO_TIERRA_KM = 6371.0
MENSAJE_BUSQUEDA = "Búsqueda exitosa"
MENSAJE_RESULTADOS = "Resultados filtrados correctamente"
MENSAJE_SIN_RESULTADOS = "No se encontraron resultados para la búsqueda"
MENSAJE_CIUDAD_OBLIGATORIA = "El parámetro ciudad es obligatorio"
MENSAJE_RANGO_PRECIOS = "El rango de precios no es valido: precio_min no puede ser mayor que precio_max"


class OrdenBusqueda(str, Enum):
    PRECIO = "precio"
    CALIFICACION = "calificacion"
    DISTANCIA = "distancia"


class FiltrosBusqueda(BaseModel):
    ciudad: str | None = None
    categoria: str | None = None
    texto: str | None = None
    precio_min: int | None = None
    precio_max: int | None = None
    calificacion_min: float | None = None
    fecha: date | None = None
    orden: OrdenBusqueda | None = None
    lat: float | None = None
    lng: float | None = None


class ResultadoBusqueda(BaseModel):
    sede_id: int
    nombre_sede: str
    empresa: str
    servicio: str
    ciudad: str
    direccion: str
    precio_desde: int
    calificacion_promedio: float | None = None
    distancia_km: float | None = None


class BusquedaResponse(BaseModel):
    filtros_aplicados: dict
    pagina: int
    total_paginas: int
    total_resultados: int
    resultados: list[ResultadoBusqueda]

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "filtros_aplicados": {
                    "precio_min": 50000,
                    "precio_max": 120000,
                    "calificacion_min": 4,
                    "orden": "distancia",
                },
                "pagina": 1,
                "total_paginas": 1,
                "total_resultados": 2,
                "resultados": [
                    {
                        "sede_id": 41,
                        "nombre_sede": "Sede Cabecera",
                        "empresa": "Spa Bella Piel S.A.S.",
                        "servicio": "Limpieza facial",
                        "ciudad": "Bucaramanga",
                        "direccion": "Carrera 33 # 48-20",
                        "precio_desde": 85000,
                        "calificacion_promedio": 4.6,
                        "distancia_km": 1.8,
                    },
                    {
                        "sede_id": 45,
                        "nombre_sede": "Sede Cañaveral",
                        "empresa": "Estética Renacer",
                        "servicio": "Limpieza facial profunda",
                        "ciudad": "Floridablanca",
                        "direccion": "Calle 30 # 25-71",
                        "precio_desde": 95000,
                        "calificacion_promedio": 4.3,
                        "distancia_km": 5.2,
                    },
                ],
            }
        }
    )


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y sin espacios repetidos, para comparar ciudades y categorías."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return " ".join(sin_tildes.lower().split())


def leer_fecha_busqueda(valor: str | None, hoy: date) -> date | None:
    if valor is None or not valor.strip():
        return None
    try:
        fecha = leer_fecha(valor)
    except ValueError:
        raise DatosInvalidos(MENSAJE_FORMATO_FECHA, {"fecha": valor}) from None
    if fecha < hoy:
        raise DatosInvalidos("La fecha no puede ser anterior a hoy", {"fecha": fecha.isoformat()})
    return fecha


def validar_filtros(filtros: FiltrosBusqueda) -> None:
    """HU-26: la ciudad es obligatoria. HU-27: un rango que no tiene sentido se rechaza
    indicando el filtro inválido."""
    if filtros.ciudad is None or not filtros.ciudad.strip():
        raise DatosInvalidos(MENSAJE_CIUDAD_OBLIGATORIA, {"ciudad": None})
    for campo in ("precio_min", "precio_max"):
        valor = getattr(filtros, campo)
        if valor is not None and valor < 0:
            raise DatosInvalidos(f"El campo {campo} no puede ser negativo", {campo: valor})
    if (
        filtros.precio_min is not None
        and filtros.precio_max is not None
        and filtros.precio_min > filtros.precio_max
    ):
        raise DatosInvalidos(
            MENSAJE_RANGO_PRECIOS, {"precio_min": filtros.precio_min, "precio_max": filtros.precio_max}
        )
    if filtros.calificacion_min is not None and not (
        CALIFICACION_MINIMA <= filtros.calificacion_min <= CALIFICACION_MAXIMA
    ):
        raise DatosInvalidos(
            f"La calificación mínima debe estar entre {CALIFICACION_MINIMA} y {CALIFICACION_MAXIMA}",
            {"calificacion_min": filtros.calificacion_min},
        )
    if (filtros.lat is None) != (filtros.lng is None):
        raise DatosInvalidos("Debe enviar lat y lng juntas", {"lat": filtros.lat, "lng": filtros.lng})
    if filtros.lat is not None and not (-90 <= filtros.lat <= 90 and -180 <= filtros.lng <= 180):
        raise DatosInvalidos(
            "La ubicación no es válida: lat va de -90 a 90 y lng de -180 a 180",
            {"lat": filtros.lat, "lng": filtros.lng},
        )
    if filtros.orden == OrdenBusqueda.DISTANCIA and filtros.lat is None:
        raise DatosInvalidos(
            "Para ordenar por distancia debe enviar su ubicación (lat y lng)", {"orden": filtros.orden.value}
        )


def atiende_el_dia(horario: list[dict], fecha: date) -> bool:
    dia = ORDEN_DIAS[fecha.weekday()].value
    return any(franja["dia"] == dia for franja in horario)


def _contiene(buscado: str | None, *textos: str) -> bool:
    return buscado is None or any(buscado in normalizar(t or "") for t in textos)


def servicio_mas_barato(sede: dict, servicios: list[dict], filtros: FiltrosBusqueda) -> dict | None:
    """Servicio activo más barato que cumple categoría, texto y rango de precio; None si no hay."""
    categoria = normalizar(filtros.categoria) if filtros.categoria else None
    texto = normalizar(filtros.texto) if filtros.texto and filtros.texto.strip() else None
    texto_en_sede = texto is not None and _contiene(texto, sede["nombre"], sede.get("empresa", ""))
    candidatos = [
        s
        for s in servicios
        if _contiene(categoria, s["categoria"])
        and (texto_en_sede or _contiene(texto, s["nombre"], s.get("descripcion", "")))
        and (filtros.precio_min is None or s["precio"] >= filtros.precio_min)
        and (filtros.precio_max is None or s["precio"] <= filtros.precio_max)
    ]
    return min(candidatos, key=lambda s: (s["precio"], s["servicio_id"])) if candidatos else None


def distancia_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Distancia en línea recta (fórmula de haversine), redondeada a un decimal."""
    fi1, fi2 = math.radians(lat1), math.radians(lat2)
    dfi = fi2 - fi1
    dlambda = math.radians(lng2 - lng1)
    h = math.sin(dfi / 2) ** 2 + math.cos(fi1) * math.cos(fi2) * math.sin(dlambda / 2) ** 2
    return round(2 * RADIO_TIERRA_KM * math.asin(math.sqrt(h)), 1)


def ordenar(resultados: list[ResultadoBusqueda], orden: OrdenBusqueda | None) -> list[ResultadoBusqueda]:
    """Precio de menor a mayor, calificación de mayor a menor (sin reseñas al final) y
    distancia de la más cercana a la más lejana. Sin orden, por id de sede."""
    if orden == OrdenBusqueda.PRECIO:
        return sorted(resultados, key=lambda r: (r.precio_desde, r.sede_id))
    if orden == OrdenBusqueda.CALIFICACION:
        return sorted(
            resultados,
            key=lambda r: (r.calificacion_promedio is None, -(r.calificacion_promedio or 0), r.sede_id),
        )
    if orden == OrdenBusqueda.DISTANCIA:
        return sorted(resultados, key=lambda r: (r.distancia_km, r.sede_id))
    return sorted(resultados, key=lambda r: r.sede_id)


def total_paginas(total: int) -> int:
    return (total + RESULTADOS_POR_PAGINA - 1) // RESULTADOS_POR_PAGINA


def paginar(resultados: list[ResultadoBusqueda], pagina: int) -> list[ResultadoBusqueda]:
    inicio = (pagina - 1) * RESULTADOS_POR_PAGINA
    return resultados[inicio : inicio + RESULTADOS_POR_PAGINA]


def filtros_aplicados(filtros: FiltrosBusqueda) -> dict:
    return filtros.model_dump(mode="json", exclude_none=True)


def usa_filtros_avanzados(filtros: FiltrosBusqueda) -> bool:
    """True si la búsqueda usa algún filtro u orden de HU-27, además de ciudad, categoría y texto."""
    return any(
        valor is not None
        for valor in (filtros.precio_min, filtros.precio_max, filtros.calificacion_min, filtros.fecha, filtros.orden)
    )

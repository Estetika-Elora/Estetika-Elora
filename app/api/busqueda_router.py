"""Endpoint de búsqueda de sedes (HU-26) con sus filtros y orden (HU-27). Solo llama al servicio
y convierte errores en HTTP.

Reutiliza la instancia de sedes del router de sedes, que guarda la calificación promedio de
cada sede (HU-49, API-I16).
"""

from fastapi import APIRouter, Query

from app.api.respuestas import RespuestaApi, RespuestaError, a_http
from app.api.sede_router import servicio as sedes
from app.domain.busqueda import (
    MENSAJE_BUSQUEDA,
    MENSAJE_CIUDAD_OBLIGATORIA,
    MENSAJE_RESULTADOS,
    MENSAJE_SIN_RESULTADOS,
    BusquedaResponse,
    FiltrosBusqueda,
    OrdenBusqueda,
    usa_filtros_avanzados,
)
from app.domain.errores import ErrorDominio
from app.repository.servicio_repository import servicio_repository
from app.service.busqueda_service import BusquedaService
from app.service.servicio_service import ServicioService

router = APIRouter(prefix="/api/v1")

servicio = BusquedaService(sedes, ServicioService(servicio_repository))


@router.get(
    "/busqueda/sedes",
    tags=["Búsqueda (HU-26, HU-27)"],
    response_model=RespuestaApi[BusquedaResponse],
    responses={
        200: {
            "description": (
                "Sedes que cumplen los filtros, en el orden pedido. Si ninguna cumple también "
                "responde 200, pero con success = false y la lista vacía"
            ),
        },
        400: {
            "model": RespuestaError,
            "description": (
                "Falta la ciudad (HU-26) o un filtro no es válido: precio_min mayor que "
                "precio_max, precio negativo, "
                "calificacion_min fuera de 1 a 5, fecha pasada o mal escrita, ubicación incompleta "
                "o fuera de rango, u orden por distancia sin lat y lng"
            ),
            "content": {
                "application/json": {
                    "example": {
                        "message": MENSAJE_CIUDAD_OBLIGATORIA,
                        "data": {"ciudad": None},
                        "success": False,
                    }
                }
            },
        },
        503: {
            "model": RespuestaError,
            "description": "No hay conexión con la base de datos",
        },
    },
    summary="Buscar sedes y servicios; filtrar y ordenar por precio, calificación y distancia",
    description=(
        "Busca sedes activas de empresas aprobadas que ofrezcan el servicio (RN-14), sin sesión "
        "iniciada. La ciudad es obligatoria (400 si no llega). Filtra además por categoría de "
        "servicio, texto libre (nombre de la sede, "
        "empresa o servicio, o descripción del servicio), rango de precio de sus servicios activos, calificación "
        "mínima de sus reseñas visibles y fecha (sedes que atienden ese día). Ordena por precio "
        "(precio_desde de menor a mayor), calificación (de mayor a menor) o distancia (de la "
        "más cercana a la más lejana, con lat y lng del usuario y las coordenadas de la sede "
        "obtenidas del servicio de mapas, API-E04). Cada resultado trae la empresa, el servicio "
        "más barato que cumple la búsqueda con su precio_desde y la calificación promedio de la "
        "sede (API-I16); si llegan lat y lng, también distancia_km. Los resultados se entregan "
        "de a 10 por página; si no hay coincidencias responde 200 con success = false."
    ),
)
def buscar_sedes(
    ciudad: str | None = Query(None, description="Obligatoria", examples=["Bucaramanga"]),
    categoria: str | None = Query(None, description="Categoría del servicio", examples=["Facial"]),
    texto: str | None = Query(None, description="Texto libre opcional", examples=["limpieza"]),
    precio_min: int | None = Query(None, examples=[50000]),
    precio_max: int | None = Query(None, examples=[120000]),
    calificacion_min: float | None = Query(None, description="De 1 a 5", examples=[4]),
    fecha: str | None = Query(None, description="YYYY-MM-DD, desde hoy", examples=["2026-12-10"]),
    orden: OrdenBusqueda | None = Query(None, description="precio, calificacion o distancia"),
    lat: float | None = Query(None, description="Latitud del usuario", examples=[7.12]),
    lng: float | None = Query(None, description="Longitud del usuario", examples=[-73.11]),
    pagina: int = Query(1, ge=1, description="Número de página, desde 1"),
):
    filtros = FiltrosBusqueda(
        ciudad=ciudad,
        categoria=categoria,
        texto=texto,
        precio_min=precio_min,
        precio_max=precio_max,
        calificacion_min=calificacion_min,
        orden=orden,
        lat=lat,
        lng=lng,
    )
    try:
        resultado = servicio.buscar(filtros, fecha, pagina)
    except ErrorDominio as error:
        raise a_http(error) from error
    if not resultado.resultados:
        return RespuestaApi(message=MENSAJE_SIN_RESULTADOS, data=resultado, success=False)
    mensaje = MENSAJE_RESULTADOS if usa_filtros_avanzados(filtros) or fecha else MENSAJE_BUSQUEDA
    return RespuestaApi(message=mensaje, data=resultado)

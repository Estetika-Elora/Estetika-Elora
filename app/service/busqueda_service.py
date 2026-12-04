"""Servicio de búsqueda de sedes (MOD-03): búsqueda de HU-26 · PRO-26 y filtros y orden de
HU-27 · PRO-27.

Flujo de `buscar`:
1. Validar que llegue la ciudad (HU-26), la fecha y los rangos de los filtros; si falta la
   ciudad o un rango es inválido responde 400.
2. Tomar las sedes activas de empresas aprobadas (RN-14) de la ciudad pedida y, si hay
   fecha, que atiendan ese día (API-I17).
3. Quedarse con las que tienen algún servicio activo de la categoría, el texto y el rango de
   precio (API-I03); un servicio desactivado (HU-25) o sin la sede asociada (HU-22) no cuenta.
4. Agregar la calificación promedio guardada de la sede (HU-49, API-I16) y aplicar la mínima.
5. Si llega la ubicación del usuario, calcular la distancia con las coordenadas de la sede
   (API-E04); ordenar y paginar.
"""

from datetime import date
from typing import Callable

from app.domain.busqueda import (
    BusquedaResponse,
    FiltrosBusqueda,
    ResultadoBusqueda,
    atiende_el_dia,
    distancia_km,
    filtros_aplicados,
    leer_fecha_busqueda,
    normalizar,
    ordenar,
    paginar,
    servicio_mas_barato,
    total_paginas,
    validar_filtros,
)
from app.service.sede_service import SedeService
from app.service.servicio_service import ServicioService


class BusquedaService:
    def __init__(
        self,
        sedes: SedeService,
        servicios: ServicioService,
        hoy: Callable[[], date] = date.today,
    ) -> None:
        self._sedes = sedes
        self._servicios = servicios
        self._hoy = hoy

    def buscar(self, filtros: FiltrosBusqueda, fecha: str | None, pagina: int) -> BusquedaResponse:
        filtros = filtros.model_copy(update={"fecha": leer_fecha_busqueda(fecha, self._hoy())})
        validar_filtros(filtros)

        resultados = [
            resultado
            for sede in self._sedes_candidatas(filtros)
            if (resultado := self._resultado(sede, filtros)) is not None
        ]
        ordenados = ordenar(resultados, filtros.orden)
        return BusquedaResponse(
            filtros_aplicados=filtros_aplicados(filtros),
            pagina=pagina,
            total_paginas=total_paginas(len(ordenados)),
            total_resultados=len(ordenados),
            resultados=paginar(ordenados, pagina),
        )

    def _sedes_candidatas(self, filtros: FiltrosBusqueda) -> list[dict]:
        ciudad = normalizar(filtros.ciudad) if filtros.ciudad else None
        return [
            sede
            for sede in self._sedes.listar_publicadas()
            if (ciudad is None or normalizar(sede["ciudad"]) == ciudad)
            and (filtros.fecha is None or atiende_el_dia(sede.get("horario", []), filtros.fecha))
        ]

    def _resultado(self, sede: dict, filtros: FiltrosBusqueda) -> ResultadoBusqueda | None:
        servicio = servicio_mas_barato(sede, self._servicios.listar_activos_de_sede(sede["sede_id"]), filtros)
        if servicio is None:
            return None
        calificacion = self._sedes.calificacion_promedio(sede["sede_id"])
        if filtros.calificacion_min is not None and (calificacion is None or calificacion < filtros.calificacion_min):
            return None
        distancia = None
        if filtros.lat is not None:
            distancia = distancia_km(filtros.lat, filtros.lng, sede["latitud"], sede["longitud"])
        return ResultadoBusqueda(
            sede_id=sede["sede_id"],
            nombre_sede=sede["nombre"],
            empresa=sede["empresa"],
            servicio=servicio["nombre"],
            ciudad=sede["ciudad"],
            direccion=sede["direccion"],
            precio_desde=servicio["precio"],
            calificacion_promedio=calificacion,
            distancia_km=distancia,
        )

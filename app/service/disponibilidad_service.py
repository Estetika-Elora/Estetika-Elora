"""Servicio de horarios disponibles (HU-23 · PRO-23): genera los bloques de un servicio.

Pasos de `generar`:
1. Validar el rango de fechas (desde hoy, hasta ≥ desde, máximo 90 días).
2. Obtener el horario de atención de la sede (API-I17); sin horario responde 422.
3. Verificar que el servicio se ofrezca en la sede y esté activo.
4. Consultar los horarios ocupados y bloqueados (API-I18).
5. Generar los bloques del tamaño de la duración del servicio y guardarlos.

`regenerar_sede` lo dispara HU-17 al guardar el horario (API-I19): regenera los próximos
30 días de cada servicio activo de la sede, cada uno con su propia duración.

`bloquear` (HU-24 · PRO-24):
1. La sede debe existir (404) y la fecha no puede ser pasada (400).
2. Si el rango se cruza con reservas confirmadas de la sede (API-I18), 409 y no se guarda.
3. Se guarda el bloqueo y se regeneran los horarios de ese día para cada servicio activo de
   la sede, sin los bloques que caen en el rango (RN-13).
"""

from datetime import date, datetime
from typing import Callable

from app.domain.bloqueo import (
    MENSAJE_RANGO_CON_RESERVAS,
    BloqueoCreate,
    BloqueoResponse,
    intervalo,
    verificar_fecha_bloqueo,
)
from app.domain.disponibilidad import (
    GeneracionRequest,
    GeneracionResponse,
    generar_bloques,
    rango_regeneracion,
    validar_rango,
)
from app.domain.errores import ConflictoEstado, PrecondicionNoCumplida
from app.domain.horario import a_minutos
from app.repository.bloque_horario_repository import BloqueHorarioRepository
from app.repository.bloqueo_repository import BloqueoRepository
from app.service.sede_service import SedeService
from app.service.servicio_service import ServicioService


class DisponibilidadService:
    def __init__(
        self,
        sede_service: SedeService,
        servicio_service: ServicioService,
        repositorio: BloqueHorarioRepository,
        bloqueos: BloqueoRepository | None = None,
        reloj: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._sedes = sede_service
        self._servicios = servicio_service
        self._repositorio = repositorio
        self._bloqueos = bloqueos
        self._reloj = reloj
        self._contador_reservas: Callable[[int, date, int, int], int] | None = None

    def generar(self, sede_id: int, servicio_id: int, datos: GeneracionRequest) -> GeneracionResponse:
        ahora = self._reloj()
        validar_rango(datos.desde, datos.hasta, ahora.date())
        horario = self._horario_configurado(sede_id, servicio_id)
        servicio = self._servicios.obtener_ofrecido_en_sede(servicio_id, sede_id)
        cantidad = self._generar_y_guardar(sede_id, servicio, horario, datos.desde, datos.hasta, ahora)
        return GeneracionResponse(
            sede_id=sede_id,
            servicio_id=servicio_id,
            desde=datos.desde,
            hasta=datos.hasta,
            duracion_min=servicio["duracion_min"],
            bloques_generados=cantidad,
        )

    def regenerar_sede(self, sede_id: int) -> None:
        ahora = self._reloj()
        horario = self._sedes.obtener_horario(sede_id).model_dump(mode="json")["horario"]
        desde, hasta = rango_regeneracion(ahora.date())
        for servicio in self._servicios.listar_activos_de_sede(sede_id):
            self._generar_y_guardar(sede_id, servicio, horario, desde, hasta, ahora)

    def bloquear(self, sede_id: int, datos: BloqueoCreate) -> BloqueoResponse:
        self._sedes.obtener_sede(sede_id)
        ahora = self._reloj()
        verificar_fecha_bloqueo(datos.fecha, ahora.date())
        inicio, fin = a_minutos(datos.hora_inicio), a_minutos(datos.hora_fin)
        reservas = 0 if self._contador_reservas is None else self._contador_reservas(sede_id, datos.fecha, inicio, fin)
        if reservas > 0:
            raise ConflictoEstado(
                MENSAJE_RANGO_CON_RESERVAS,
                {"sede_id": sede_id, "fecha": datos.fecha.isoformat(), "reservas_en_rango": reservas},
            )

        bloqueo = self._bloqueos.crear({"sede_id": sede_id, **datos.model_dump(), "creado_en": ahora})
        horario = self._sedes.obtener_horario(sede_id).model_dump(mode="json")["horario"]
        for servicio in self._servicios.listar_activos_de_sede(sede_id):
            self._generar_y_guardar(sede_id, servicio, horario, datos.fecha, datos.fecha, ahora)
        return BloqueoResponse.model_validate(bloqueo)

    def registrar_contador_reservas(self, contador: Callable[[int, date, int, int], int]) -> None:
        """Recibe la función de Reservas que cuenta las reservas confirmadas de una sede que se
        cruzan con un rango de una fecha (API-I18). Se conecta en reserva_router, porque
        Reservas ya depende de este servicio."""
        self._contador_reservas = contador

    def listar_bloques(self, sede_id: int, servicio_id: int, fecha: date) -> dict:
        """API-I03: bloques generados de un servicio en una sede para una fecha.

        Devuelve {"nombre": str, "duracion_min": int, "horas": ["HH:MM", ...]} en orden.
        """
        servicio = self._servicios.obtener_ofrecido_en_sede(servicio_id, sede_id)
        bloques = self._repositorio.listar(sede_id, servicio_id, fecha)
        return {
            "nombre": servicio["nombre"],
            "duracion_min": servicio["duracion_min"],
            "horas": [b["hora"] for b in bloques],
        }

    def _horario_configurado(self, sede_id: int, servicio_id: int) -> list[dict]:
        horario = self._sedes.obtener_horario(sede_id).model_dump(mode="json")["horario"]
        if not horario:
            raise PrecondicionNoCumplida(
                "La sede no tiene horario de atención configurado",
                {"sede_id": sede_id, "servicio_id": servicio_id},
            )
        return horario

    def _generar_y_guardar(
        self, sede_id: int, servicio: dict, horario: list[dict], desde: date, hasta: date, ahora: datetime
    ) -> int:
        servicio_id = servicio["servicio_id"]
        ocupados = self._ocupados(sede_id, servicio_id, desde, hasta)
        bloques = generar_bloques(horario, desde, hasta, servicio["duracion_min"], ocupados, ahora)
        return self._repositorio.reemplazar_en_rango(sede_id, servicio_id, desde, hasta, bloques)

    def _ocupados(self, sede_id: int, servicio_id: int, desde: date, hasta: date) -> list[tuple[date, int, int]]:
        """Intervalos bloqueados en la agenda de la sede (HU-24).

        Las reservas confirmadas no se restan aquí: HU-36 las quita al consultar los horarios
        libres, así un horario cancelado vuelve a quedar libre sin regenerar.
        """
        if self._bloqueos is None:
            return []
        return [intervalo(b) for b in self._bloqueos.listar_en_rango(sede_id, desde, hasta)]

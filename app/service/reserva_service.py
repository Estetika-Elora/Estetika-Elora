"""Servicio de reservas (MOD-05).

`consultar_disponibilidad` (HU-36 · PRO-36):
1. Validar el formato de la fecha (YYYY-MM-DD); si no, 400.
2. Pedir al catálogo los horarios generados para la sede, el servicio y la fecha (API-I03).
   Si el servicio no existe o no se ofrece en la sede responde 404.
3. Quitar los horarios con reserva confirmada (RN-21) y los que ya empezaron.

El usuario que reserva, consulta su historial o modifica una reserva es el del token.

`crear` (HU-37 · PRO-37):
1. Verificar que la cuenta exista y esté activa (API-I04, RN-04); suspendida responde 403.
2. Verificar que el horario siga libre (API-I03); si no, 409.
3. Guardar la reserva en estado CONFIRMED. Si otra petición tomó el mismo horario al mismo
   tiempo, el repositorio la rechaza y también responde 409 (RN-21).
4. Enviar el correo de confirmación (API-E03). Si el correo falla, la reserva se conserva y
   la respuesta lo indica con `correo_enviado = false`.

`consultar_historial` (HU-05 · PRO-05):
1. Verificar que la cuenta exista (API-I04); si no, 404.
2. Validar el rango de fechas opcional; formato inválido o rango invertido responde 400.
3. Pedir las reservas del usuario (API-I11), filtrarlas por el rango y ordenarlas de la más
   reciente a la más antigua, con el nombre de la sede y del servicio de cada una.

`modificar` (HU-39 · PRO-39):
1. Buscar la reserva; si no existe, 404.
2. Consultar la política de cancelación de la empresa de la sede (API-I02).
3. RN-24: la reserva debe ser del usuario (403), seguir CONFIRMED (409) y faltar al menos las
   horas mínimas de la política para la cita (422, con las horas restantes).
4. Cancelar: pasa a CANCELLED y su horario queda libre.
   Reprogramar: el horario nuevo debe estar entre los libres (API-I03); si no, 409. La
   reserva toma la nueva fecha y hora y el horario anterior queda libre.
5. Avisar a la empresa por correo (API-E03). Si el correo falla, el cambio se conserva y la
   respuesta lo indica con `correo_enviado = false`.

`cerrar` (HU-40 · PRO-40):
1. Buscar la reserva; si no existe, 404.
2. RN-25: debe seguir CONFIRMED (si no, 409) y su cita ya debe haber empezado (si no, 422).
3. Guardar el resultado (COMPLETED o NO_SHOW). Si otro cierre llegó primero, 409.
4. Informar si la reseña quedó habilitada (API-I21): solo con COMPLETED.
"""

from datetime import date, datetime
from typing import Callable

from app.domain.bloqueo import se_cruzan
from app.domain.errores import (
    ConflictoEstado,
    RecursoDuplicado,
    RecursoNoEncontrado,
    ServicioExternoNoDisponible,
)
from app.domain.reserva import (
    MENSAJE_HORARIO_NO_DISPONIBLE,
    MENSAJE_MISMO_HORARIO,
    MENSAJE_RESERVA_NO_MODIFICABLE,
    MENSAJE_RESERVA_NO_EXISTE,
    MENSAJE_RESERVA_YA_CERRADA,
    NOMBRE_NO_DISPONIBLE,
    CierreRequest,
    CierreResponse,
    DisponibilidadResponse,
    EstadoReserva,
    HistorialItem,
    HistorialResponse,
    AccionReserva,
    ReservaCreate,
    ReservaModificacion,
    ReservaModificacionResponse,
    ReservaResponse,
    filtrar_horarios_libres,
    filtrar_y_ordenar_historial,
    leer_fecha_consulta,
    leer_rango_historial,
    resena_habilitada,
    verificar_puede_cerrar,
    verificar_puede_modificar,
    verificar_puede_reservar,
)
from app.domain.horario import a_minutos
from app.repository.reserva_repository import ReservaRepository
from app.service.disponibilidad_service import DisponibilidadService
from app.service.empresa_service import EmpresaService
from app.service.plantillas_correo import correo_reserva_confirmada, correo_reserva_modificada_empresa
from app.service.sede_service import SedeService
from app.service.servicio_service import ServicioService
from app.service.usuario_service import ServicioCorreo, UsuarioService


class ReservaService:
    def __init__(
        self,
        repositorio: ReservaRepository,
        disponibilidad: DisponibilidadService,
        sedes: SedeService,
        usuarios: UsuarioService,
        correo: ServicioCorreo,
        servicios: ServicioService,
        empresas: EmpresaService | None = None,
        reloj: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._repositorio = repositorio
        self._disponibilidad = disponibilidad
        self._sedes = sedes
        self._usuarios = usuarios
        self._correo = correo
        self._servicios = servicios
        self._empresas = empresas
        self._reloj = reloj

    def consultar_disponibilidad(self, sede_id: int, servicio_id: int, fecha: str) -> DisponibilidadResponse:
        return self._disponibilidad_del_dia(sede_id, servicio_id, leer_fecha_consulta(fecha))[0]

    def crear(self, datos: ReservaCreate, usuario_id: int) -> ReservaResponse:
        usuario = self._usuarios.obtener_cuenta(usuario_id)
        verificar_puede_reservar(usuario)

        disponibilidad, nombre_servicio = self._disponibilidad_del_dia(datos.sede_id, datos.servicio_id, datos.fecha)
        if datos.hora not in disponibilidad.horarios_libres:
            raise RecursoDuplicado(MENSAJE_HORARIO_NO_DISPONIBLE, self._datos_horario(datos))
        nombre_sede = self._sedes.obtener_nombre(datos.sede_id)

        reserva = self._repositorio.crear(
            {
                "usuario_id": usuario_id,
                "sede_id": datos.sede_id,
                "servicio_id": datos.servicio_id,
                "fecha": datos.fecha,
                "hora": datos.hora,
                "estado": EstadoReserva.CONFIRMED,
                "creada_en": self._reloj(),
            }
        )
        if reserva is None:
            raise RecursoDuplicado(MENSAJE_HORARIO_NO_DISPONIBLE, self._datos_horario(datos))

        return ReservaResponse(
            reserva_id=reserva["reserva_id"],
            sede=nombre_sede,
            servicio=nombre_servicio,
            fecha=reserva["fecha"],
            hora=reserva["hora"],
            estado=reserva["estado"],
            correo_enviado=self._enviar_confirmacion(usuario, reserva, nombre_sede, nombre_servicio),
        )

    def consultar_historial(
        self, usuario_id: int, desde: str | None, hasta: str | None
    ) -> HistorialResponse:
        self._usuarios.obtener_cuenta(usuario_id)
        inicio, fin = leer_rango_historial(desde, hasta)
        reservas = filtrar_y_ordenar_historial(
            self._repositorio.listar_por_usuario(usuario_id), inicio, fin
        )

        sedes: dict[int, str] = {}
        servicios: dict[int, str] = {}
        items = [
            HistorialItem(
                reserva_id=r["reserva_id"],
                sede=self._nombre(sedes, r["sede_id"], self._sedes.obtener_nombre),
                servicio=self._nombre(servicios, r["servicio_id"], self._nombre_servicio),
                fecha=r["fecha"],
                hora=r["hora"],
                estado=r["estado"],
            )
            for r in reservas
        ]
        return HistorialResponse(usuario_id=usuario_id, total=len(items), reservas=items)

    def cerrar(self, reserva_id: int, datos: CierreRequest) -> CierreResponse:
        reserva = self._repositorio.obtener_por_id(reserva_id)
        if reserva is None:
            raise RecursoNoEncontrado(MENSAJE_RESERVA_NO_EXISTE, {"reserva_id": reserva_id})
        verificar_puede_cerrar(reserva, self._reloj())

        estado = EstadoReserva(datos.resultado.value)
        cerrada = self._repositorio.cerrar(reserva_id, estado, self._reloj())
        if cerrada is None:
            actual = self._repositorio.obtener_por_id(reserva_id)
            raise ConflictoEstado(
                MENSAJE_RESERVA_YA_CERRADA,
                {"reserva_id": reserva_id, "estado": EstadoReserva(actual["estado"]).value},
            )
        return CierreResponse(
            reserva_id=reserva_id,
            estado=cerrada["estado"],
            resena_habilitada=resena_habilitada(cerrada["estado"]),
        )

    def modificar(self, reserva_id: int, datos: ReservaModificacion, usuario_id: int) -> ReservaModificacionResponse:
        reserva = self.obtener(reserva_id)
        sede = self._sedes.obtener_sede(reserva["sede_id"])
        empresa = self._empresas.obtener(sede["empresa_id"])
        politica = self._empresas.obtener_politica_cancelacion(sede["empresa_id"])
        ahora = self._reloj()
        verificar_puede_modificar(reserva, usuario_id, datos.accion, politica.horas_minimas_antelacion, ahora)

        if datos.accion == AccionReserva.CANCELAR:
            actualizada = self._repositorio.cancelar(reserva_id, ahora)
            if actualizada is None:
                raise self._ya_no_modificable(reserva_id)
        else:
            actualizada = self._reprogramar(reserva, datos)

        return ReservaModificacionResponse(
            reserva_id=reserva_id,
            estado=actualizada["estado"],
            fecha=actualizada["fecha"],
            hora=actualizada["hora"],
            horario_liberado=True,
            fecha_cancelacion=actualizada.get("cancelada_en"),
            correo_enviado=self._avisar_empresa(empresa, sede, reserva, actualizada, datos.accion),
        )

    def _reprogramar(self, reserva: dict, datos: ReservaModificacion) -> dict:
        nuevo = {
            "sede_id": reserva["sede_id"],
            "servicio_id": reserva["servicio_id"],
            "fecha": datos.nueva_fecha.isoformat(),
            "hora": datos.nueva_hora,
        }
        if datos.nueva_fecha == reserva["fecha"] and datos.nueva_hora == reserva["hora"]:
            raise RecursoDuplicado(MENSAJE_MISMO_HORARIO, {"reserva_id": reserva["reserva_id"], **nuevo})
        disponibilidad, _ = self._disponibilidad_del_dia(reserva["sede_id"], reserva["servicio_id"], datos.nueva_fecha)
        if datos.nueva_hora not in disponibilidad.horarios_libres:
            raise RecursoDuplicado(MENSAJE_HORARIO_NO_DISPONIBLE, nuevo)
        actualizada = self._repositorio.reprogramar(reserva["reserva_id"], datos.nueva_fecha, datos.nueva_hora)
        if actualizada is None:
            actual = self.obtener(reserva["reserva_id"])
            if actual["estado"] != EstadoReserva.CONFIRMED:
                raise self._ya_no_modificable(reserva["reserva_id"])
            raise RecursoDuplicado(MENSAJE_HORARIO_NO_DISPONIBLE, nuevo)
        return actualizada

    def _ya_no_modificable(self, reserva_id: int) -> ConflictoEstado:
        actual = self.obtener(reserva_id)
        return ConflictoEstado(
            MENSAJE_RESERVA_NO_MODIFICABLE,
            {"reserva_id": reserva_id, "estado": EstadoReserva(actual["estado"]).value},
        )

    def _avisar_empresa(
        self, empresa: dict, sede: dict, anterior: dict, actualizada: dict, accion: AccionReserva
    ) -> bool:
        destinatario = empresa.get("correo_contacto") or empresa.get("correo_representante")
        if not destinatario:
            return False
        horario_nuevo = None
        if accion == AccionReserva.REPROGRAMAR:
            horario_nuevo = f"{actualizada['fecha'].isoformat()} {actualizada['hora']}"
        correo = correo_reserva_modificada_empresa(
            destinatario,
            empresa["razon_social"],
            anterior["reserva_id"],
            accion.value,
            sede["nombre"],
            self._nombre({}, anterior["servicio_id"], self._nombre_servicio),
            f"{anterior['fecha'].isoformat()} {anterior['hora']}",
            horario_nuevo,
        )
        try:
            self._correo.enviar(correo)
        except ServicioExternoNoDisponible:
            return False
        return True

    def obtener(self, reserva_id: int) -> dict:
        """API-I10: la reserva con su estado, para otros módulos (p. ej. las reseñas)."""
        reserva = self._repositorio.obtener_por_id(reserva_id)
        if reserva is None:
            raise RecursoNoEncontrado(MENSAJE_RESERVA_NO_EXISTE, {"reserva_id": reserva_id})
        return reserva

    def contar_futuras(self, sede_id: int) -> int:
        """API-I18: reservas confirmadas de la sede que todavía no han pasado."""
        return self._repositorio.contar_futuras_confirmadas(sede_id, self._reloj())

    def contar_en_rango(self, sede_id: int, fecha: date, inicio: int, fin: int) -> int:
        """API-I18: reservas confirmadas de la sede que se cruzan con el rango [inicio, fin) en
        minutos de esa fecha, según la duración de cada servicio (HU-24)."""
        return sum(
            1
            for r in self._repositorio.listar_confirmadas_de_sede(sede_id, fecha)
            if se_cruzan(
                inicio,
                fin,
                a_minutos(r["hora"]),
                a_minutos(r["hora"]) + self._servicios.obtener(r["servicio_id"])["duracion_min"],
            )
        )

    def contar_futuras_servicio(self, servicio_id: int, sede_id: int | None = None) -> int:
        """API-I18: reservas confirmadas del servicio que todavía no han pasado, en todas sus sedes
        o solo en una (HU-22, HU-25)."""
        return self._repositorio.contar_futuras_confirmadas_servicio(servicio_id, self._reloj(), sede_id)

    def _disponibilidad_del_dia(
        self, sede_id: int, servicio_id: int, fecha: date
    ) -> tuple[DisponibilidadResponse, str]:
        self._sedes.verificar_activa(sede_id)
        bloques = self._disponibilidad.listar_bloques(sede_id, servicio_id, fecha)
        reservadas = {r["hora"] for r in self._repositorio.listar_confirmadas(sede_id, servicio_id, fecha)}
        respuesta = DisponibilidadResponse(
            sede_id=sede_id,
            servicio_id=servicio_id,
            fecha=fecha,
            duracion_min=bloques["duracion_min"],
            horarios_libres=filtrar_horarios_libres(fecha, bloques["horas"], reservadas, self._reloj()),
        )
        return respuesta, bloques["nombre"]

    def _enviar_confirmacion(self, usuario: dict, reserva: dict, sede: str, servicio: str) -> bool:
        correo = correo_reserva_confirmada(
            usuario["correo"],
            usuario["nombre"],
            reserva["reserva_id"],
            sede,
            servicio,
            reserva["fecha"].isoformat(),
            reserva["hora"],
        )
        try:
            self._correo.enviar(correo)
        except ServicioExternoNoDisponible:
            return False
        return True

    def _nombre_servicio(self, servicio_id: int) -> str:
        return self._servicios.obtener(servicio_id)["nombre"]

    @staticmethod
    def _nombre(cache: dict[int, str], clave: int, buscar: Callable[[int], str]) -> str:
        """Nombre de una sede o servicio; si ya no existe se muestra como no disponible."""
        if clave not in cache:
            try:
                cache[clave] = buscar(clave)
            except RecursoNoEncontrado:
                cache[clave] = NOMBRE_NO_DISPONIBLE
        return cache[clave]

    @staticmethod
    def _datos_horario(datos: ReservaCreate) -> dict:
        return {
            "sede_id": datos.sede_id,
            "servicio_id": datos.servicio_id,
            "fecha": datos.fecha.isoformat(),
            "hora": datos.hora,
        }

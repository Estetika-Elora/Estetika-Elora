"""Repositorio de reservas en memoria (lista de diccionarios).

Cada reserva es {"reserva_id", "usuario_id", "sede_id", "servicio_id", "fecha", "hora",
"estado", "creada_en"} y, al cerrarse (HU-40), "cerrada_en"; al cancelarse (HU-39),
"cancelada_en". Los identificadores empiezan en 1050 para coincidir con los casos de prueba
de la HU-37.
"""

import copy
import threading
from datetime import date, datetime, time

from app.domain.reserva import EstadoReserva


class ReservaRepository:
    def __init__(self, id_inicial: int = 1050) -> None:
        self._reservas: list[dict] = []
        self._siguiente_id = id_inicial
        self._candado = threading.Lock()

    def _horario_ocupado(self, sede_id: int, servicio_id: int, fecha: date, hora: str) -> bool:
        return any(
            r["sede_id"] == sede_id
            and r["servicio_id"] == servicio_id
            and r["fecha"] == fecha
            and r["hora"] == hora
            and r["estado"] == EstadoReserva.CONFIRMED
            for r in self._reservas
        )

    def crear(self, datos: dict) -> dict | None:
        """Guarda la reserva. Devuelve None si ese horario ya tiene una reserva confirmada
        para la misma sede y servicio (RN-21, como un índice único)."""
        with self._candado:
            if self._horario_ocupado(datos["sede_id"], datos["servicio_id"], datos["fecha"], datos["hora"]):
                return None
            reserva = {"reserva_id": self._siguiente_id, **datos}
            self._reservas.append(reserva)
            self._siguiente_id += 1
            return copy.deepcopy(reserva)

    def obtener_por_id(self, reserva_id: int) -> dict | None:
        for reserva in self._reservas:
            if reserva["reserva_id"] == reserva_id:
                return copy.deepcopy(reserva)
        return None

    def cerrar(self, reserva_id: int, estado: EstadoReserva, cerrada_en: datetime) -> dict | None:
        """Cambia el estado solo si la reserva sigue CONFIRMED. Devuelve None si ya no lo está,
        para que dos cierres al mismo tiempo no se pisen."""
        with self._candado:
            for reserva in self._reservas:
                if reserva["reserva_id"] == reserva_id:
                    if reserva["estado"] != EstadoReserva.CONFIRMED:
                        return None
                    reserva.update({"estado": estado, "cerrada_en": cerrada_en})
                    return copy.deepcopy(reserva)
        return None

    def cancelar(self, reserva_id: int, cancelada_en: datetime) -> dict | None:
        """Cancela la reserva solo si sigue CONFIRMED; así su horario queda libre."""
        with self._candado:
            for reserva in self._reservas:
                if reserva["reserva_id"] == reserva_id:
                    if reserva["estado"] != EstadoReserva.CONFIRMED:
                        return None
                    reserva.update({"estado": EstadoReserva.CANCELLED, "cancelada_en": cancelada_en})
                    return copy.deepcopy(reserva)
        return None

    def reprogramar(self, reserva_id: int, fecha: date, hora: str) -> dict | None:
        """Mueve la reserva si sigue CONFIRMED y el horario nuevo está libre (RN-21).

        Devuelve None si no se pudo, para que dos cambios al mismo tiempo no se pisen.
        """
        with self._candado:
            for reserva in self._reservas:
                if reserva["reserva_id"] == reserva_id:
                    if reserva["estado"] != EstadoReserva.CONFIRMED or self._horario_ocupado(
                        reserva["sede_id"], reserva["servicio_id"], fecha, hora
                    ):
                        return None
                    reserva.update({"fecha": fecha, "hora": hora})
                    return copy.deepcopy(reserva)
        return None

    def listar_confirmadas(self, sede_id: int, servicio_id: int, fecha: date) -> list[dict]:
        return [
            copy.deepcopy(r)
            for r in self._reservas
            if r["sede_id"] == sede_id
            and r["servicio_id"] == servicio_id
            and r["fecha"] == fecha
            and r["estado"] == EstadoReserva.CONFIRMED
        ]

    def listar_por_usuario(self, usuario_id: int) -> list[dict]:
        """API-I11: todas las reservas del usuario, en cualquier estado."""
        return [copy.deepcopy(r) for r in self._reservas if r["usuario_id"] == usuario_id]

    def contar_futuras_confirmadas(self, sede_id: int, ahora: datetime) -> int:
        return self._contar_futuras(ahora, sede_id=sede_id)

    def contar_futuras_confirmadas_servicio(
        self, servicio_id: int, ahora: datetime, sede_id: int | None = None
    ) -> int:
        filtros = {"servicio_id": servicio_id} if sede_id is None else {"servicio_id": servicio_id, "sede_id": sede_id}
        return self._contar_futuras(ahora, **filtros)

    def _contar_futuras(self, ahora: datetime, **filtros: int) -> int:
        return sum(
            1
            for r in self._reservas
            if all(r[campo] == valor for campo, valor in filtros.items())
            and r["estado"] == EstadoReserva.CONFIRMED
            and datetime.combine(r["fecha"], time.fromisoformat(r["hora"])) > ahora
        )

    def listar_confirmadas_de_sede(self, sede_id: int, fecha: date) -> list[dict]:
        """API-I18: reservas confirmadas de la sede en una fecha, de cualquier servicio (HU-24)."""
        return [
            copy.deepcopy(r)
            for r in self._reservas
            if r["sede_id"] == sede_id and r["fecha"] == fecha and r["estado"] == EstadoReserva.CONFIRMED
        ]


reserva_repository = ReservaRepository()

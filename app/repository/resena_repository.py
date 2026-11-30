"""Repositorio de reseñas en memoria (lista de diccionarios).

Los datos se pierden al reiniciar el servidor. Cuando se defina la base de datos, solo
cambia esta clase; el servicio sigue usando los mismos métodos.
"""

import copy
import threading


class ResenaRepository:
    def __init__(self, id_inicial: int = 415) -> None:
        self._resenas: list[dict] = []
        self._siguiente_id = id_inicial
        self._candado = threading.Lock()

    def crear(self, datos: dict) -> dict | None:
        """Guarda la reseña. Devuelve None si la reserva ya tiene una (RN-33, como un índice único)."""
        with self._candado:
            if any(r["reserva_id"] == datos["reserva_id"] for r in self._resenas):
                return None
            resena = {"resena_id": self._siguiente_id, **datos}
            self._resenas.append(resena)
            self._siguiente_id += 1
            return copy.deepcopy(resena)

    def obtener_por_reserva(self, reserva_id: int) -> dict | None:
        for resena in self._resenas:
            if resena["reserva_id"] == reserva_id:
                return copy.deepcopy(resena)
        return None

    def listar_por_sede(self, sede_id: int) -> list[dict]:
        return [copy.deepcopy(r) for r in self._resenas if r["sede_id"] == sede_id]


resena_repository = ResenaRepository()

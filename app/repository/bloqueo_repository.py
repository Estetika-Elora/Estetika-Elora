"""Repositorio de bloqueos de agenda en memoria (lista de diccionarios).

Cada bloqueo es {"bloqueo_id", "sede_id", "fecha", "hora_inicio", "hora_fin", "motivo",
"creado_en"}. Los identificadores empiezan en 31 para coincidir con los casos de prueba de
la HU-24.
"""

import copy
import threading
from datetime import date


class BloqueoRepository:
    def __init__(self, id_inicial: int = 31) -> None:
        self._bloqueos: list[dict] = []
        self._siguiente_id = id_inicial
        self._candado = threading.Lock()

    def crear(self, datos: dict) -> dict:
        with self._candado:
            bloqueo = {"bloqueo_id": self._siguiente_id, **copy.deepcopy(datos)}
            self._bloqueos.append(bloqueo)
            self._siguiente_id += 1
            return copy.deepcopy(bloqueo)

    def listar_en_rango(self, sede_id: int, desde: date, hasta: date) -> list[dict]:
        return [
            copy.deepcopy(b)
            for b in self._bloqueos
            if b["sede_id"] == sede_id and desde <= b["fecha"] <= hasta
        ]


bloqueo_repository = BloqueoRepository()

"""Servicio de servicios del catálogo (MOD-03).

Los horarios (HU-23), las reservas (HU-37) y la búsqueda (HU-27) no leen el repositorio de
servicios directamente; pasan por aquí, que hace las veces de API interna del módulo.

`cambiar_estado` (HU-25 · PRO-25):
1. El servicio debe existir (404) y su empresa estar aprobada (RN-07, 403).
2. Si ya tiene ese estado, 409.
3. Para desactivarlo no puede tener reservas futuras confirmadas (API-I18, 409).
4. Se guarda el estado; el servicio, sus reservas pasadas y sus reseñas se conservan.
5. Al activarlo se regeneran los horarios disponibles de sus sedes (API-I19).

El contador de reservas y el regenerador de horarios se conectan desde los routers, porque
Reservas y Disponibilidad ya dependen de este servicio.
"""

from typing import Callable

from app.domain.errores import ConflictoEstado, PrecondicionNoCumplida, RecursoNoEncontrado
from app.domain.estados import EstadoRegistro
from app.domain.servicio import (
    MENSAJE_SERVICIO_CON_RESERVAS,
    ServicioEstadoResponse,
    ServicioEstadoUpdate,
    esta_activo,
    se_ofrece_en,
)
from app.repository.servicio_repository import ServicioRepository
from app.service.empresa_service import EmpresaService


class ServicioService:
    def __init__(self, repositorio: ServicioRepository, empresas: EmpresaService | None = None) -> None:
        self._repositorio = repositorio
        self._empresas = empresas
        self._contador_reservas: Callable[[int], int] | None = None
        self._regenerador_sede: Callable[[int], bool] | None = None

    def obtener(self, servicio_id: int) -> dict:
        servicio = self._repositorio.obtener_por_id(servicio_id)
        if servicio is None:
            raise RecursoNoEncontrado("El servicio no existe", {"servicio_id": servicio_id})
        return servicio

    def obtener_ofrecido_en_sede(self, servicio_id: int, sede_id: int) -> dict:
        """El servicio debe existir, ofrecerse en la sede y estar activo."""
        servicio = self.obtener(servicio_id)
        if not se_ofrece_en(servicio, sede_id):
            raise RecursoNoEncontrado(
                "El servicio no se ofrece en la sede indicada",
                {"servicio_id": servicio_id, "sede_id": sede_id},
            )
        if not esta_activo(servicio["estado"]):
            raise PrecondicionNoCumplida(
                "El servicio no está activo",
                {"servicio_id": servicio_id, "estado": servicio["estado"].value},
            )
        return servicio

    def listar_activos_de_sede(self, sede_id: int) -> list[dict]:
        return [s for s in self._repositorio.listar_por_sede(sede_id) if esta_activo(s["estado"])]

    def cambiar_estado(self, servicio_id: int, datos: ServicioEstadoUpdate) -> ServicioEstadoResponse:
        servicio = self.obtener(servicio_id)
        if self._empresas is not None:
            self._empresas.verificar_aprobada(servicio["empresa_id"])
        if servicio["estado"] == datos.estado:
            raise ConflictoEstado(
                f"El servicio ya se encuentra en estado {datos.estado.value}",
                {"servicio_id": servicio_id, "estado": datos.estado.value},
            )

        if datos.estado == EstadoRegistro.INACTIVE:
            reservas_futuras = self._contar_reservas_futuras(servicio_id)
            if reservas_futuras > 0:
                raise ConflictoEstado(
                    MENSAJE_SERVICIO_CON_RESERVAS,
                    {"servicio_id": servicio_id, "reservas_futuras": reservas_futuras},
                )

        self._repositorio.actualizar(servicio_id, {"estado": datos.estado})
        if datos.estado == EstadoRegistro.ACTIVE and self._regenerador_sede is not None:
            for sede_id in servicio.get("sedes", []):
                self._regenerador_sede(sede_id)
        return ServicioEstadoResponse(servicio_id=servicio_id, nombre=servicio["nombre"], estado=datos.estado)

    def registrar_contador_reservas(self, contador: Callable[[int], int]) -> None:
        """Recibe la función de Reservas que cuenta las reservas futuras confirmadas de un servicio (API-I18)."""
        self._contador_reservas = contador

    def registrar_regenerador_sede(self, regenerador: Callable[[int], bool]) -> None:
        """Recibe la función de Sedes que regenera los horarios disponibles de una sede (API-I19)."""
        self._regenerador_sede = regenerador

    def _contar_reservas_futuras(self, servicio_id: int) -> int:
        return 0 if self._contador_reservas is None else self._contador_reservas(servicio_id)

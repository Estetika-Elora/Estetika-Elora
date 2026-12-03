"""Servicio de servicios del catálogo (MOD-03).

Los horarios (HU-23), las reservas (HU-37) y la búsqueda (HU-27) no leen el repositorio de
servicios directamente; pasan por aquí, que hace las veces de API interna del módulo.

`crear` y `actualizar` (HU-21 · PRO-21):
1. La empresa debe estar aprobada (RN-07, 403); al editar, el servicio debe ser suyo (404).
2. La duración es múltiplo de 15 y el precio mayor que cero (RN-11, 400, en el dominio).
3. El servicio nace ACTIVE y sin sedes; se asocian con HU-22. Si al editar cambia la
   duración, se regeneran los horarios de sus sedes (API-I19).

`asociar_sedes` (HU-22 · PRO-22):
1. El servicio debe existir (404) y su empresa estar aprobada (RN-07, 403).
2. Cada sede se consulta en Sedes (API-I17): debe existir (404), ser de la misma empresa y
   estar activa (RN-12, 400).
3. No se quita una sede donde el servicio tiene reservas futuras confirmadas (API-I18, 409).
4. La lista reemplaza a la anterior y se generan los horarios de las sedes nuevas (API-I19);
   la búsqueda lee la relación directamente, así que queda al día.

`cambiar_estado` (HU-25 · PRO-25):
1. El servicio debe existir (404) y su empresa estar aprobada (RN-07, 403).
2. Si ya tiene ese estado, 409.
3. Para desactivarlo no puede tener reservas futuras confirmadas (API-I18, 409).
4. Se guarda el estado; el servicio, sus reservas pasadas y sus reseñas se conservan.
5. Al activarlo se regeneran los horarios disponibles de sus sedes (API-I19).

El contador de reservas, el regenerador de horarios y la consulta de sedes se conectan desde
los routers, porque Reservas, Disponibilidad y Sedes ya dependen de este servicio.
"""

from typing import Callable

from app.domain.errores import ConflictoEstado, DatosInvalidos, PrecondicionNoCumplida, RecursoNoEncontrado
from app.domain.estados import EstadoRegistro
from app.domain.servicio import (
    MENSAJE_SERVICIO_CON_RESERVAS,
    SedeAsociada,
    ServicioCreate,
    ServicioEstadoResponse,
    ServicioEstadoUpdate,
    ServicioResponse,
    ServicioSedesResponse,
    ServicioSedesUpdate,
    ServicioUpdate,
    esta_activo,
    se_ofrece_en,
)
from app.repository.servicio_repository import ServicioRepository
from app.service.empresa_service import EmpresaService


class ServicioService:
    def __init__(self, repositorio: ServicioRepository, empresas: EmpresaService | None = None) -> None:
        self._repositorio = repositorio
        self._empresas = empresas
        self._contador_reservas: Callable[[int, int | None], int] | None = None
        self._regenerador_sede: Callable[[int], bool] | None = None
        self._proveedor_sedes: Callable[[int], dict] | None = None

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

    def crear(self, empresa_id: int, datos: ServicioCreate) -> ServicioResponse:
        self._empresas.verificar_aprobada(empresa_id)
        servicio = self._repositorio.crear(
            {"empresa_id": empresa_id, **datos.model_dump(), "estado": EstadoRegistro.ACTIVE, "sedes": []}
        )
        return ServicioResponse.model_validate(servicio)

    def actualizar(self, empresa_id: int, servicio_id: int, datos: ServicioUpdate) -> ServicioResponse:
        self._empresas.verificar_aprobada(empresa_id)
        servicio = self.obtener(servicio_id)
        if servicio["empresa_id"] != empresa_id:
            raise RecursoNoEncontrado("El servicio no existe", {"servicio_id": servicio_id})
        cambios = datos.model_dump(exclude_none=True)
        actualizado = self._repositorio.actualizar(servicio_id, cambios)
        if cambios.get("duracion_min", servicio["duracion_min"]) != servicio["duracion_min"]:
            self._regenerar_sedes(actualizado)
        return ServicioResponse.model_validate(actualizado)

    def asociar_sedes(self, servicio_id: int, datos: ServicioSedesUpdate) -> ServicioSedesResponse:
        servicio = self.obtener(servicio_id)
        self._empresas.verificar_aprobada(servicio["empresa_id"])
        sedes = [self._sede_valida(servicio, sede_id) for sede_id in datos.sedes]

        for sede_id in set(servicio.get("sedes", [])) - set(datos.sedes):
            reservas_futuras = self._contar_reservas_futuras(servicio_id, sede_id)
            if reservas_futuras > 0:
                raise ConflictoEstado(
                    f"No se puede quitar la sede {sede_id}: el servicio tiene reservas futuras en ella",
                    {"servicio_id": servicio_id, "sede_id": sede_id, "reservas_futuras": reservas_futuras},
                )

        nuevas = [sede_id for sede_id in datos.sedes if sede_id not in servicio.get("sedes", [])]
        actualizado = self._repositorio.actualizar(servicio_id, {"sedes": list(datos.sedes)})
        self._regenerar_sedes({**actualizado, "sedes": nuevas})
        return ServicioSedesResponse(
            servicio_id=servicio_id,
            nombre=servicio["nombre"],
            sedes=[SedeAsociada(sede_id=s["sede_id"], nombre=s["nombre"]) for s in sedes],
        )

    def _sede_valida(self, servicio: dict, sede_id: int) -> dict:
        """RN-12: la sede existe, es de la empresa del servicio y está activa."""
        sede = self._proveedor_sedes(sede_id)
        data = {"servicio_id": servicio["servicio_id"], "sede_id": sede_id}
        if sede["empresa_id"] != servicio["empresa_id"]:
            raise DatosInvalidos(f"La sede {sede_id} no pertenece a la empresa del servicio", data)
        if sede["estado"] != EstadoRegistro.ACTIVE:
            raise DatosInvalidos(f"La sede {sede_id} no está activa", data)
        return sede

    def _regenerar_sedes(self, servicio: dict) -> None:
        if self._regenerador_sede is None or not esta_activo(servicio["estado"]):
            return
        for sede_id in servicio.get("sedes", []):
            self._regenerador_sede(sede_id)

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

        actualizado = self._repositorio.actualizar(servicio_id, {"estado": datos.estado})
        self._regenerar_sedes(actualizado)
        return ServicioEstadoResponse(servicio_id=servicio_id, nombre=servicio["nombre"], estado=datos.estado)

    def registrar_contador_reservas(self, contador: Callable[[int, int | None], int]) -> None:
        """Recibe la función de Reservas que cuenta las reservas futuras confirmadas de un servicio,
        en todas sus sedes o en una (API-I18)."""
        self._contador_reservas = contador

    def registrar_proveedor_sedes(self, proveedor: Callable[[int], dict]) -> None:
        """Recibe la función de Sedes que entrega los datos de una sede (API-I17)."""
        self._proveedor_sedes = proveedor

    def registrar_regenerador_sede(self, regenerador: Callable[[int], bool]) -> None:
        """Recibe la función de Sedes que regenera los horarios disponibles de una sede (API-I19)."""
        self._regenerador_sede = regenerador

    def _contar_reservas_futuras(self, servicio_id: int, sede_id: int | None = None) -> int:
        return 0 if self._contador_reservas is None else self._contador_reservas(servicio_id, sede_id)

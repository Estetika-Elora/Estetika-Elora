"""Servicio de sedes.

- HU-16 · PRO-16: CRUD de sedes con dirección validada en el mapa.
- HU-17 · PRO-17: horario de atención de la sede (se guarda en el campo `horario`).
  Al guardarlo se regeneran los horarios disponibles de la sede (HU-23).
- HU-20 · PRO-20: activar o desactivar la sede. No se desactiva si tiene reservas futuras
  confirmadas (RN-10); una sede inactiva no se puede reservar.
- HU-29 · PRO-29: detalle público de una sede activa con su empresa, servicios activos,
  política de cancelación (API-I02) y últimas reseñas visibles (API-I16). Mientras no exista
  el módulo de reseñas, el detalle sale sin reseñas; ese módulo se conecta con
  `registrar_proveedor_resenas`.
- HU-15 · PRO-15: perfil público de una empresa aprobada con sus sedes activas y la
  calificación promedio de las reseñas visibles de esas sedes (API-I16).
- HU-49 · PRO-49: guarda en la sede la calificación promedio y el total de reseñas visibles
  que calcula el módulo de reseñas, para la búsqueda y la consulta de calificación.
"""

from typing import Callable

from app.domain.empresa import PerfilPublicoEmpresaResponse, SedePublica
from app.domain.errores import ConflictoEstado, DatosInvalidos, RecursoNoEncontrado
from app.domain.resena import calcular_promedio
from app.domain.estados import EstadoRegistro
from app.domain.horario import HorarioResponse, HorarioUpdate, apertura_menor_que_cierre
from app.domain.sede import (
    SedeCreate,
    SedeDetalleResponse,
    SedeEstadoResponse,
    SedeEstadoUpdate,
    SedeResponse,
    SedeUpdate,
    ServicioSede,
    direccion_completa,
    resumir_resenas,
)
from app.repository.sede_repository import SedeRepository
from app.service.empresa_service import EmpresaService
from app.service.mapas_service import Coordenadas, MapasService
from app.service.servicio_service import ServicioService


class SedeService:
    def __init__(
        self,
        repositorio: SedeRepository,
        empresa_service: EmpresaService,
        mapas_service: MapasService,
        servicio_service: ServicioService | None = None,
    ) -> None:
        self._repositorio = repositorio
        self._empresas = empresa_service
        self._mapas = mapas_service
        self._servicios = servicio_service
        self._proveedor_resenas: Callable[[int], list[dict]] | None = None
        self._regenerador: Callable[[int], None] | None = None
        self._contador_reservas: Callable[[int], int] | None = None

    def crear(self, empresa_id: int, datos: SedeCreate) -> SedeResponse:
        self._empresas.verificar_aprobada(empresa_id)  # RN-07
        coordenadas = self._validar_direccion(datos.direccion, datos.ciudad)
        sede = self._repositorio.crear(
            {
                "empresa_id": empresa_id,
                **datos.model_dump(),
                "latitud": coordenadas.latitud,
                "longitud": coordenadas.longitud,
                "estado": EstadoRegistro.ACTIVE,
            }
        )
        return SedeResponse.model_validate(sede)

    def listar(self, empresa_id: int) -> list[SedeResponse]:
        self._empresas.obtener(empresa_id)
        return [SedeResponse.model_validate(s) for s in self._repositorio.listar_por_empresa(empresa_id)]

    def obtener(self, empresa_id: int, sede_id: int) -> SedeResponse:
        self._empresas.obtener(empresa_id)
        return SedeResponse.model_validate(self._buscar_de_empresa(empresa_id, sede_id))

    def actualizar(self, empresa_id: int, sede_id: int, datos: SedeUpdate) -> SedeResponse:
        self._empresas.verificar_aprobada(empresa_id)  # RN-07
        sede = self._buscar_de_empresa(empresa_id, sede_id)
        cambios = datos.model_dump(exclude_none=True)

        direccion = cambios.get("direccion", sede["direccion"])
        ciudad = cambios.get("ciudad", sede["ciudad"])
        if direccion != sede["direccion"] or ciudad != sede["ciudad"]:
            coordenadas = self._validar_direccion(direccion, ciudad)
            cambios["latitud"] = coordenadas.latitud
            cambios["longitud"] = coordenadas.longitud

        return SedeResponse.model_validate(self._repositorio.actualizar(sede_id, cambios))

    def eliminar(self, empresa_id: int, sede_id: int) -> SedeResponse:
        # Pendiente RN-10: no borrar una sede con reservas futuras (cuando exista MOD-05).
        self._empresas.verificar_aprobada(empresa_id)  # RN-07
        self._buscar_de_empresa(empresa_id, sede_id)
        return SedeResponse.model_validate(self._repositorio.eliminar(sede_id))

    def configurar_horario(self, sede_id: int, datos: HorarioUpdate) -> HorarioResponse:
        """HU-17: guarda el horario de atención en la sede y reemplaza el anterior."""
        sede = self._buscar(sede_id)
        self._empresas.verificar_aprobada(sede["empresa_id"])
        for franja in datos.horario:
            if not apertura_menor_que_cierre(franja.apertura, franja.cierre):
                raise DatosInvalidos(
                    "La hora de apertura debe ser menor que la de cierre",
                    {"dia": franja.dia.value, "apertura": franja.apertura, "cierre": franja.cierre},
                )

        horario = [franja.model_dump(mode="json") for franja in datos.horario]
        self._repositorio.actualizar(sede_id, {"horario": horario})
        return HorarioResponse(
            sede_id=sede_id,
            horario=horario,
            disponibilidad_regenerada=self.regenerar_disponibilidad(sede_id),
        )

    def cambiar_estado(self, sede_id: int, datos: SedeEstadoUpdate) -> SedeEstadoResponse:
        """HU-20: activa o desactiva la sede; con reservas futuras confirmadas no se desactiva."""
        sede = self._buscar(sede_id)
        self._empresas.verificar_aprobada(sede["empresa_id"])
        if sede["estado"] == datos.estado:
            raise ConflictoEstado(
                f"La sede ya se encuentra en estado {datos.estado.value}",
                {"sede_id": sede_id, "estado": datos.estado.value},
            )

        reservas_futuras = self._contar_reservas_futuras(sede_id)
        if datos.estado == EstadoRegistro.INACTIVE and reservas_futuras > 0:
            raise ConflictoEstado(
                "No se puede desactivar la sede porque tiene reservas futuras confirmadas",
                {"sede_id": sede_id, "reservas_futuras": reservas_futuras},
            )

        self._repositorio.actualizar(sede_id, {"estado": datos.estado})
        if datos.estado == EstadoRegistro.ACTIVE:
            self.regenerar_disponibilidad(sede_id)
        return SedeEstadoResponse(sede_id=sede_id, estado=datos.estado, reservas_futuras=reservas_futuras)

    def verificar_activa(self, sede_id: int) -> dict:
        """Una sede inactiva se trata como inexistente para reservar y para la búsqueda."""
        sede = self._repositorio.obtener_por_id(sede_id)
        if sede is None or sede["estado"] != EstadoRegistro.ACTIVE:
            raise RecursoNoEncontrado("La sede no existe o no está activa", {"sede_id": sede_id})
        return sede

    def obtener_detalle(self, sede_id: int) -> SedeDetalleResponse:
        """HU-29: reúne los datos de la sede, su empresa, servicios, política y reseñas."""
        sede = self.verificar_activa(sede_id)
        empresa = self._empresas.obtener(sede["empresa_id"])
        politica = self._empresas.obtener_politica_cancelacion(sede["empresa_id"])
        servicios = [] if self._servicios is None else self._servicios.listar_activos_de_sede(sede_id)
        promedio, ultimas = resumir_resenas(self._resenas_de(sede_id))
        return SedeDetalleResponse(
            sede_id=sede_id,
            nombre=sede["nombre"],
            empresa=empresa["razon_social"],
            direccion=direccion_completa(sede),
            telefono=sede["telefono"],
            servicios=[ServicioSede.model_validate(s) for s in servicios],
            politica_cancelacion_horas=politica.horas_minimas_antelacion,
            calificacion_promedio=promedio,
            ultimas_resenas=ultimas,
        )

    def obtener_perfil_publico_empresa(self, empresa_id: int) -> PerfilPublicoEmpresaResponse:
        """HU-15: datos públicos de la empresa, sus sedes activas y su calificación promedio."""
        empresa = self._empresas.obtener_publica(empresa_id)
        sedes = [
            s
            for s in self._repositorio.listar_por_empresa(empresa_id)
            if s["estado"] == EstadoRegistro.ACTIVE
        ]
        resenas = [r for s in sedes for r in self._resenas_de(s["sede_id"])]
        logo = empresa.get("logo")
        return PerfilPublicoEmpresaResponse(
            empresa_id=empresa_id,
            razon_social=empresa["razon_social"],
            descripcion=empresa.get("descripcion"),
            logo_url=logo["url"] if logo else None,
            calificacion_promedio=calcular_promedio(resenas),
            sedes=[SedePublica(sede_id=s["sede_id"], nombre=s["nombre"], ciudad=s["ciudad"]) for s in sedes],
        )

    def obtener_horario(self, sede_id: int) -> HorarioResponse:
        """API-I17: horario de atención de la sede; lista vacía si no está configurado."""
        sede = self._buscar(sede_id)
        return HorarioResponse(sede_id=sede_id, horario=sede.get("horario", []))

    def obtener_sede(self, sede_id: int) -> dict:
        """API-I17: datos de la sede para otros módulos (p. ej. su empresa, al cancelar una reserva)."""
        return self._buscar(sede_id)

    def listar_publicadas(self) -> list[dict]:
        """RN-14: sedes activas de empresas aprobadas, las únicas que aparecen en la búsqueda.

        Cada sede trae en `empresa` la razón social de su empresa.
        """
        return [
            {**s, "empresa": self._empresas.obtener(s["empresa_id"])["razon_social"]}
            for s in self._repositorio.listar()
            if s["estado"] == EstadoRegistro.ACTIVE and self._empresas.esta_aprobada(s["empresa_id"])
        ]

    def calificacion_promedio(self, sede_id: int) -> float | None:
        """HU-49: promedio guardado de las reseñas visibles de la sede (RN-35); None si no tiene."""
        return self._buscar(sede_id).get("calificacion_promedio")

    def guardar_calificacion(self, sede_id: int, promedio: float | None, total: int) -> None:
        """HU-49: guarda el promedio y el total que recalcula el módulo de reseñas."""
        self._buscar(sede_id)
        self._repositorio.actualizar(sede_id, {"calificacion_promedio": promedio, "total_resenas": total})

    def obtener_nombre(self, sede_id: int) -> str:
        """Nombre de la sede para otros módulos (p. ej. la confirmación de una reserva)."""
        return self._buscar(sede_id)["nombre"]

    def registrar_regenerador(self, regenerador: Callable[[int], None]) -> None:
        """Recibe la función de HU-23 que regenera los horarios de una sede.

        Se conecta al armar los servicios (sede_router) para evitar una importación circular:
        la disponibilidad también necesita leer el horario de la sede.
        """
        self._regenerador = regenerador

    def registrar_contador_reservas(self, contador: Callable[[int], int]) -> None:
        """Recibe la función de Reservas que cuenta las reservas futuras confirmadas (API-I18).

        Se conecta en reserva_router por la misma razón que el regenerador: Reservas ya
        depende de este servicio.
        """
        self._contador_reservas = contador

    def registrar_proveedor_resenas(self, proveedor: Callable[[int], list[dict]]) -> None:
        """Recibe la función de Calificaciones y Reseñas que lista las reseñas de una sede (API-I16).

        Cada reseña es un dict con `calificacion`, `comentario`, `fecha` y `visible`. Se conecta
        cuando exista ese módulo, igual que el contador de reservas.
        """
        self._proveedor_resenas = proveedor

    def _resenas_de(self, sede_id: int) -> list[dict]:
        return [] if self._proveedor_resenas is None else self._proveedor_resenas(sede_id)

    def _contar_reservas_futuras(self, sede_id: int) -> int:
        return 0 if self._contador_reservas is None else self._contador_reservas(sede_id)

    def regenerar_disponibilidad(self, sede_id: int) -> bool:
        """API-I19: regenera los horarios disponibles de los servicios de la sede."""
        if self._regenerador is None:
            return False
        self._regenerador(sede_id)
        return True

    def _buscar(self, sede_id: int) -> dict:
        sede = self._repositorio.obtener_por_id(sede_id)
        if sede is None:
            raise RecursoNoEncontrado("La sede no existe", {"sede_id": sede_id})
        return sede

    def _buscar_de_empresa(self, empresa_id: int, sede_id: int) -> dict:
        """Una sede de otra empresa se trata como inexistente."""
        sede = self._repositorio.obtener_por_id(sede_id)
        if sede is None or sede["empresa_id"] != empresa_id:
            raise RecursoNoEncontrado("La sede no existe", {"sede_id": sede_id})
        return sede

    def _validar_direccion(self, direccion: str, ciudad: str) -> Coordenadas:
        coordenadas = self._mapas.geocodificar(direccion, ciudad)
        if coordenadas is None:
            raise DatosInvalidos(
                "La dirección no pudo ser validada en el mapa",
                {"direccion": direccion, "ciudad": ciudad},
            )
        return coordenadas

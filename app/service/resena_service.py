"""Servicio de reseñas (HU-46 · PRO-46): calificar y comentar un servicio ya recibido.

Flujo de `registrar`:
1. La reserva debe existir (API-I10) y la cuenta del usuario también.
2. La reserva debe ser del usuario, su cuenta no puede estar suspendida y la cita debe estar
   COMPLETED (RN-31, RN-04).
3. Solo se guarda una reseña por reserva (RN-33).
4. Se devuelve la reseña con el promedio de la sede recalculado con las reseñas visibles (RN-35).

`listar_publicas` (HU-50 · PRO-50):
1. La sede debe existir y estar activa; si no, 404.
2. Solo se muestran las reseñas visibles (RN-34), con la respuesta de la sede si la tiene
   (HU-47; mientras no exista, sale en null).
3. Se ordenan por más recientes o mejor calificadas y se entregan 10 por página.

Este servicio también es la API-I16 para otros módulos: `listar_de_sede` alimenta el detalle
de la sede (HU-29) y el perfil público de la empresa (HU-15).
"""

from datetime import datetime, timezone
from typing import Callable

from app.domain.errores import RecursoDuplicado
from app.domain.resena import (
    MENSAJE_RESENA_DUPLICADA,
    OrdenResenas,
    ResenaCreate,
    ResenaPublica,
    ResenaResponse,
    ResenasSedeResponse,
    calcular_promedio,
    ordenar_y_paginar,
    total_paginas,
    verificar_puede_resenar,
)
from app.repository.resena_repository import ResenaRepository
from app.service.reserva_service import ReservaService
from app.service.sede_service import SedeService
from app.service.usuario_service import UsuarioService


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


class ResenaService:
    def __init__(
        self,
        repositorio: ResenaRepository,
        reservas: ReservaService,
        usuarios: UsuarioService,
        sedes: SedeService | None = None,
        reloj: Callable[[], datetime] = _ahora_utc,
    ) -> None:
        self._repositorio = repositorio
        self._reservas = reservas
        self._usuarios = usuarios
        self._sedes = sedes
        self._reloj = reloj

    def registrar(self, datos: ResenaCreate) -> ResenaResponse:
        reserva = self._reservas.obtener(datos.reserva_id)
        usuario = self._usuarios.obtener_cuenta(datos.usuario_id)
        verificar_puede_resenar(reserva, usuario, datos.usuario_id)

        data = {"reserva_id": datos.reserva_id}
        if self._repositorio.obtener_por_reserva(datos.reserva_id) is not None:
            raise RecursoDuplicado(MENSAJE_RESENA_DUPLICADA, data)

        resena = self._repositorio.crear(
            {
                "reserva_id": datos.reserva_id,
                "usuario_id": datos.usuario_id,
                "sede_id": reserva["sede_id"],
                "servicio_id": reserva["servicio_id"],
                "calificacion": datos.calificacion,
                "comentario": datos.comentario,
                "fecha": self._reloj(),
                "visible": True,
            }
        )
        if resena is None:
            raise RecursoDuplicado(MENSAJE_RESENA_DUPLICADA, data)

        return ResenaResponse(
            resena_id=resena["resena_id"],
            reserva_id=resena["reserva_id"],
            sede_id=resena["sede_id"],
            calificacion=resena["calificacion"],
            comentario=resena["comentario"],
            calificacion_promedio_sede=calcular_promedio(self.listar_de_sede(resena["sede_id"])),
        )

    def listar_publicas(self, sede_id: int, orden: OrdenResenas, pagina: int) -> ResenasSedeResponse:
        if self._sedes is not None:
            self._sedes.verificar_activa(sede_id)
        total, resenas = ordenar_y_paginar(self._repositorio.listar_por_sede(sede_id), orden, pagina)
        return ResenasSedeResponse(
            sede_id=sede_id,
            orden=orden,
            pagina=pagina,
            total=total,
            total_paginas=total_paginas(total),
            resenas=[
                ResenaPublica(
                    resena_id=r["resena_id"],
                    calificacion=r["calificacion"],
                    comentario=r["comentario"],
                    fecha=r["fecha"].date(),
                    respuesta=r.get("respuesta"),
                )
                for r in resenas
            ],
        )

    def listar_de_sede(self, sede_id: int) -> list[dict]:
        """API-I16: reseñas de la sede con su visibilidad; quien las muestra filtra las ocultas."""
        return self._repositorio.listar_por_sede(sede_id)

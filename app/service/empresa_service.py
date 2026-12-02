
"""Servicios de empresa: registro HU-11, edición HU-14, consulta HU-15,
política de cancelación HU-19 y aprobación/rechazo FUN-13.

Los demás módulos (sedes y productos) consultan las empresas a través
de esta clase y no acceden directamente al repositorio.
"""

import logging
from datetime import date, datetime
from html import escape
from typing import Protocol

from app.domain.empresa import (
    HORAS_MINIMAS_ANTELACION_DEFECTO,
    MENSAJE_EMPRESA_NO_DISPONIBLE,
    EmpresaCreate,
    EmpresaPerfilResponse,
    EmpresaResponse,
    EmpresaUpdate,
    EstadoEmpresa,
    PoliticaCancelacionResponse,
    PoliticaCancelacionUpdate,
    CambioEstadoEmpresa,
    CambioEstadoEmpresaResponse,
    DecisionEmpresa,
    puede_publicar,
)

from app.domain.errores import (
    DatosInvalidos,
    ErrorDominio,
    OperacionNoPermitida,
    RecursoDuplicado,
    RecursoNoEncontrado,
    ServicioExternoNoDisponible,
    PrecondicionNoCumplida,
    ConflictoEstado,
)

from app.domain.usuario import CambioRol, Rol

from app.domain.imagen import ArchivoImagen, validar_imagenes

from app.repository.empresa_repository import EmpresaRepository
from app.repository.usuario_repository import UsuarioRepository

from app.service.almacenamiento_service import (
    AlmacenamientoCloudinary,
    AlmacenamientoLocal,
)

from app.service.correo_service import Correo, CorreoConsola

from app.service.plantillas_correo import (
    correo_solicitud_empresa_recibida,
)

from app.service.rol_usuario_service import RolUsuarioService


logger = logging.getLogger(__name__)

SUBCARPETA_EMPRESAS = "empresas"


class ServicioCorreo(Protocol):
    def enviar(self, correo: Correo) -> None:
        ...


class EmpresaService:

    def __init__(
        self,
        repositorio: EmpresaRepository,
        correo: ServicioCorreo | None = None,
        almacenamiento: AlmacenamientoCloudinary | AlmacenamientoLocal | None = None,
        usuarios: UsuarioRepository | None = None,
        servicio_roles: RolUsuarioService | None = None,
    ) -> None:

        self._repositorio = repositorio
        self._almacenamiento = almacenamiento

        # Servicio de correo reutilizable.
        self._correo = correo or CorreoConsola()

        # Dependencias para asignación de roles (API-I15).
        self._usuarios = usuarios
        self._servicio_roles = servicio_roles

    # ==========================================================
    # HU-11: REGISTRAR EMPRESA
    # ==========================================================

    def registrar(self, datos: EmpresaCreate) -> EmpresaResponse:
        """RN-06: registra NIT único y asigna PENDING_APPROVAL."""

        existente = self._repositorio.obtener_por_nit(datos.nit)

        if existente is not None:
            raise RecursoDuplicado(
                "El NIT ya se encuentra registrado",
                {"nit": datos.nit},
            )

        empresa = self._repositorio.crear(
            {
                **datos.model_dump(),
                "estado": EstadoEmpresa.PENDING_APPROVAL,
            }
        )

        if empresa is None:
            raise RecursoDuplicado(
                "El NIT ya se encuentra registrado",
                {"nit": datos.nit},
            )

        correo = correo_solicitud_empresa_recibida(
            destinatario=empresa["correo_representante"],
            nombre=empresa["representante"],
            razon_social=empresa["razon_social"],
            nit=empresa["nit"],
        )

        try:
            self._correo.enviar(correo)

        except ServicioExternoNoDisponible:
            self._repositorio.eliminar(empresa["empresa_id"])
            raise

        return EmpresaResponse.model_validate(empresa)

    # ==========================================================
    # CONSULTAR EMPRESA
    # ==========================================================

    def obtener(self, empresa_id: int) -> dict:

        empresa = self._repositorio.obtener_por_id(empresa_id)

        if empresa is None:
            raise RecursoNoEncontrado(
                "La empresa no existe",
                {"empresa_id": empresa_id},
            )

        return empresa

    # ==========================================================
    # HU-14: ACTUALIZAR PERFIL
    # ==========================================================

    def actualizar_perfil(
        self,
        empresa_id: int,
        datos: EmpresaUpdate,
        logo: ArchivoImagen | None,
    ) -> EmpresaPerfilResponse:

        empresa = self.obtener(empresa_id)

        if datos.nit is not None and datos.nit.strip() != empresa["nit"]:
            raise DatosInvalidos(
                "El NIT de la empresa no se puede modificar",
                {"empresa_id": empresa_id},
            )

        if (
            datos.razon_social is not None
            and " ".join(datos.razon_social.split())
            != empresa["razon_social"]
        ):
            raise DatosInvalidos(
                "La razón social de la empresa no se puede modificar",
                {"empresa_id": empresa_id},
            )

        cambios = datos.model_dump(
            exclude_none=True,
            exclude={"nit", "razon_social"},
        )

        if not cambios and logo is None:
            raise DatosInvalidos(
                "Debe enviar al menos un campo o un logo para actualizar",
                {"empresa_id": empresa_id},
            )

        logo_anterior = None

        if logo is not None:

            validar_imagenes(
                [logo],
                obligatorio=True,
                recurso="logo",
            )

            if self._almacenamiento is None:
                raise ServicioExternoNoDisponible(
                    "El almacenamiento de imágenes no está disponible",
                    {"empresa_id": empresa_id},
                )

            guardado = self._almacenamiento.guardar(
                logo,
                f"{SUBCARPETA_EMPRESAS}/{empresa_id}",
            )

            cambios["logo"] = vars(guardado)
            logo_anterior = empresa.get("logo")

        actualizada = self._repositorio.actualizar(
            empresa_id,
            cambios,
        )

        if logo_anterior:
            self._borrar_logo_sin_fallar(logo_anterior)

        return self._a_perfil(actualizada)

    def _borrar_logo_sin_fallar(self, logo: dict) -> None:
        """Borra el logo reemplazado sin afectar la edición."""

        try:
            self._almacenamiento.eliminar(
                logo["identificador"]
            )

        except ErrorDominio:
            logger.warning(
                "No se pudo borrar el logo anterior %s",
                logo["identificador"],
            )

    @staticmethod
    def _a_perfil(empresa: dict) -> EmpresaPerfilResponse:

        logo = empresa.get("logo")

        return EmpresaPerfilResponse(
            empresa_id=empresa["empresa_id"],
            razon_social=empresa["razon_social"],
            descripcion=empresa.get("descripcion"),
            telefono=empresa.get("telefono"),
            correo_contacto=empresa.get("correo_contacto"),
            logo_url=logo["url"] if logo else None,
        )

    # ==========================================================
    # HU-15: CONSULTAR EMPRESA PÚBLICA
    # ==========================================================

    def obtener_publica(self, empresa_id: int) -> dict:
        """Solo muestra empresas aprobadas (RN-07)."""

        empresa = self._repositorio.obtener_por_id(empresa_id)

        if empresa is None or not puede_publicar(empresa["estado"]):
            raise RecursoNoEncontrado(
                MENSAJE_EMPRESA_NO_DISPONIBLE,
                {"empresa_id": empresa_id},
            )

        return empresa

    # ==========================================================
    # RN-07: VERIFICAR APROBACIÓN
    # ==========================================================

    def verificar_aprobada(self, empresa_id: int) -> dict:

        empresa = self.obtener(empresa_id)

        estado = empresa["estado"]

        if not isinstance(estado, EstadoEmpresa):
            estado = EstadoEmpresa(estado)

        if not puede_publicar(estado):
            raise OperacionNoPermitida(
                "La empresa no está aprobada para publicar en la plataforma",
                {
                    "empresa_id": empresa_id,
                    "estado": estado.value,
                },
            )

        return empresa

    # ==========================================================
    # FUN-13 / PRO-13: APROBAR O RECHAZAR EMPRESA
    # ==========================================================

    @staticmethod
    def _leer_campo_documento(documento, campo: str):
        """Permite leer documentos almacenados como diccionarios o modelos."""

        if isinstance(documento, dict):
            return documento.get(campo)

        return getattr(documento, campo, None)

    def _validar_documentos_legales(self, empresa_id: int) -> None:
        """
        RN-07 / RN-08:
        Comprueba que existan los tres documentos legales
        y que no estén vencidos.
        """

        documentos = self._repositorio.obtener_documentos_legales(
            empresa_id
        ) or {}

        documentos_requeridos = [
            "rut",
            "camara_comercio",
            "permiso_sanitario",
        ]

        documentos_faltantes = []

        # Primera validación: existencia y datos de cada documento.
        for nombre in documentos_requeridos:

            documento = documentos.get(nombre)

            nombre_archivo = self._leer_campo_documento(
                documento,
                "nombre_archivo",
            )

            url = self._leer_campo_documento(
                documento,
                "url",
            )

            if (
                documento is None
                or not isinstance(nombre_archivo, str)
                or not nombre_archivo.strip()
                or not isinstance(url, str)
                or not url.strip()
            ):
                documentos_faltantes.append(nombre)

        if documentos_faltantes:
            raise PrecondicionNoCumplida(
                "La empresa no tiene cargados todos los documentos legales",
                {
                    "empresa_id": empresa_id,
                    "documentos_faltantes": documentos_faltantes,
                },
            )

        # Segunda validación: fechas de vencimiento.
        documentos_vencidos = []

        for nombre in documentos_requeridos:

            documento = documentos[nombre]

            vencimiento = self._leer_campo_documento(
                documento,
                "fecha_vencimiento",
            )

            if vencimiento is None:
                continue

            if isinstance(vencimiento, datetime):
                vencimiento = vencimiento.date()

            elif isinstance(vencimiento, str):

                try:
                    vencimiento = date.fromisoformat(vencimiento)

                except ValueError as error:
                    raise DatosInvalidos(
                        "La fecha de vencimiento de un documento no es válida",
                        {"documento": nombre},
                    ) from error

            if not isinstance(vencimiento, date):
                raise DatosInvalidos(
                    "La fecha de vencimiento de un documento no es válida",
                    {"documento": nombre},
                )

            if vencimiento < date.today():
                documentos_vencidos.append(nombre)

        if documentos_vencidos:
            raise PrecondicionNoCumplida(
                "La empresa tiene documentos legales vencidos",
                {
                    "empresa_id": empresa_id,
                    "documentos_vencidos": documentos_vencidos,
                },
            )

    def cambiar_estado(
        self,
        empresa_id: int,
        datos: CambioEstadoEmpresa,
        administrador_id: int,
    ) -> CambioEstadoEmpresaResponse:
        """
        FUN-13 / PRO-13:

        Permite aprobar o rechazar una solicitud de registro empresarial.

        administrador_id debe proceder del usuario autenticado mediante JWT.
        Nunca debe recibirse directamente del cuerpo de la petición.
        """

        # ------------------------------------------------------
        # 1. Consultar empresa
        # ------------------------------------------------------

        empresa = self.obtener(empresa_id)

        estado_actual = EstadoEmpresa(empresa["estado"])

        # Solo se revisan empresas listas para revisión.
        if estado_actual != EstadoEmpresa.READY_FOR_REVIEW:
            raise ConflictoEstado(
                "La empresa no se encuentra lista para revisión",
                {
                    "empresa_id": empresa_id,
                    "estado": estado_actual.value,
                },
            )

        destinatario = empresa.get("correo_representante")

        if not destinatario:
            raise DatosInvalidos(
                "La empresa no tiene registrado el correo de su representante",
                {"empresa_id": empresa_id},
            )

        usuario_representante = None
        respaldo_rol = None
        rol_asignado = None

        # ------------------------------------------------------
        # 2. PROCESO DE APROBACIÓN
        # ------------------------------------------------------

        if datos.decision == DecisionEmpresa.APROBAR:

            # Verificar RUT, cámara de comercio y permiso sanitario.
            self._validar_documentos_legales(empresa_id)

            # Comprobar que los servicios necesarios estén configurados.
            if (
                self._usuarios is None
                or self._servicio_roles is None
            ):
                raise ServicioExternoNoDisponible(
                    "El servicio de asignación de roles no está configurado",
                    {"empresa_id": empresa_id},
                )

            # Buscar al representante mediante su correo.
            usuario_representante = (
                self._usuarios.obtener_por_correo(destinatario)
            )

            if usuario_representante is None:
                raise RecursoNoEncontrado(
                    "No existe una cuenta registrada para el representante de la empresa",
                    {"correo_representante": destinatario},
                )

            rol_actual = usuario_representante["rol"]

            if not isinstance(rol_actual, Rol):
                try:
                    rol_actual = Rol(rol_actual)
                except ValueError as error:
                    raise DatosInvalidos(
                        "El rol actual del representante no es válido",
                        {
                            "usuario_id": usuario_representante["usuario_id"]
                        },
                    ) from error

            # --------------------------------------------------
            # 3. API-I15: ASIGNAR ADMINISTRADOR DE EMPRESA
            # --------------------------------------------------

            if rol_actual != Rol.ADMINISTRADOR_EMPRESA:

                # Guardar información para poder revertir el cambio
                # si posteriormente falla la actualización o el correo.
                respaldo_rol = {
                    "rol": usuario_representante["rol"],
                    "historial_rol": usuario_representante.get(
                        "historial_rol",
                        [],
                    ),
                }

                self._servicio_roles.cambiar_rol(
                    usuario_representante["usuario_id"],
                    CambioRol(
                        rol=Rol.ADMINISTRADOR_EMPRESA,
                        modificado_por=administrador_id,
                    ),
                )

            rol_asignado = Rol.ADMINISTRADOR_EMPRESA.value

            nuevo_estado = EstadoEmpresa.APPROVED

            mensaje = "Empresa aprobada correctamente"

        # ------------------------------------------------------
        # 4. PROCESO DE RECHAZO
        # ------------------------------------------------------

        else:

            nuevo_estado = EstadoEmpresa.REJECTED

            mensaje = "Empresa rechazada correctamente"

        # ------------------------------------------------------
        # 5. ACTUALIZAR ESTADO Y OBSERVACIONES
        # ------------------------------------------------------

        actualizada = self._repositorio.actualizar_estado_y_observaciones(
            empresa_id,
            nuevo_estado,
            datos.observaciones,
        )

        if actualizada is None:

            # Revertir el rol si ya había sido asignado.
            if respaldo_rol is not None:
                self._usuarios.actualizar(
                    usuario_representante["usuario_id"],
                    respaldo_rol,
                )

            raise RecursoNoEncontrado(
                "La empresa no existe",
                {"empresa_id": empresa_id},
            )

        # ------------------------------------------------------
        # 6. API-E03: NOTIFICAR RESULTADO POR CORREO
        # ------------------------------------------------------

        nombre = empresa.get(
            "representante",
            "Representante",
        )

        razon_social = empresa["razon_social"]

        resultado = (
            "APROBADA"
            if nuevo_estado == EstadoEmpresa.APPROVED
            else "RECHAZADA"
        )

        observaciones = (
            datos.observaciones or "Sin observaciones"
        )

        correo = Correo(
            destinatario=destinatario,
            nombre_destinatario=nombre,
            asunto="Resultado de la solicitud de empresa - Estetika Elora",
            html=f"""
                <html>
                <body>
                    <h2>Resultado de la revisión de tu empresa</h2>

                    <p>Hola, {escape(nombre)}.</p>

                    <p>
                        La solicitud de registro de
                        <strong>{escape(razon_social)}</strong>
                        ha sido <strong>{resultado}</strong>.
                    </p>

                    <p>
                        <strong>Observaciones:</strong>
                        {escape(observaciones)}
                    </p>

                    <p>Estetika Elora</p>
                </body>
                </html>
            """,
            texto=(
                f"Hola, {nombre}.\n\n"
                f"La solicitud de {razon_social} ha sido {resultado}.\n\n"
                f"Observaciones: {observaciones}"
            ),
        )

        try:

            self._correo.enviar(correo)

        except ServicioExternoNoDisponible:

            # Si falla el correo, se revierte el estado de la empresa.
            self._repositorio.actualizar_estado_y_observaciones(
                empresa_id,
                estado_actual,
                empresa.get("observaciones"),
            )

            # Revertir también el rol del representante.
            if respaldo_rol is not None:
                self._usuarios.actualizar(
                    usuario_representante["usuario_id"],
                    respaldo_rol,
                )

            raise

        # ------------------------------------------------------
        # 7. RESPUESTA EXITOSA
        # ------------------------------------------------------

        return CambioEstadoEmpresaResponse(
            empresa_id=empresa_id,
            razon_social=razon_social,
            estado=nuevo_estado,
            observaciones=datos.observaciones,
            rol_asignado=rol_asignado,
        )

    # ==========================================================
    # HU-19: CONFIGURAR POLÍTICA DE CANCELACIÓN
    # ==========================================================

    def configurar_politica_cancelacion(
        self,
        empresa_id: int,
        datos: PoliticaCancelacionUpdate,
    ) -> PoliticaCancelacionResponse:

        self.verificar_aprobada(empresa_id)

        politica = {
            "horas_minimas_antelacion": datos.horas_minimas_antelacion,
            "vigente_desde": date.today(),
        }

        self._repositorio.actualizar(
            empresa_id,
            {"politica_cancelacion": politica},
        )

        return PoliticaCancelacionResponse(
            empresa_id=empresa_id,
            **politica,
        )

    def obtener_politica_cancelacion(
        self,
        empresa_id: int,
    ) -> PoliticaCancelacionResponse:

        empresa = self.obtener(empresa_id)

        politica = empresa.get("politica_cancelacion") or {
            "horas_minimas_antelacion": HORAS_MINIMAS_ANTELACION_DEFECTO,
            "vigente_desde": None,
        }

        return PoliticaCancelacionResponse(
            empresa_id=empresa_id,
            **politica,
        )

    # ==========================================================
    # LISTAR EMPRESAS
    # ==========================================================

    def listar(self) -> list[EmpresaResponse]:
        """Devuelve todas las empresas registradas."""

        empresas = self._repositorio.listar()

        return [
            EmpresaResponse.model_validate(empresa)
            for empresa in empresas
        ]

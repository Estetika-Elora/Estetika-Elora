"""Servicios de empresa: registro HU-11, documentos legales HU-12, aprobación o rechazo HU-13,
edición del perfil HU-14, consulta pública HU-15, política de cancelación HU-19 y reglas RN-07.

Los demás módulos (sedes, productos y reservas) consultan las empresas a través de esta
clase, no acceden directamente al repositorio.

`cargar_documentos` (HU-12 · PRO-12):
1. La empresa debe existir (404) y no estar aprobada (409).
2. Cada archivo se valida antes de subir cualquiera: PDF, JPG o PNG de máximo 5 MB (400).
3. Se suben al almacenamiento (API-E05) y reemplazan a los del mismo tipo; si falla, 503.
4. Con los tres documentos la solicitud pasa a READY_FOR_REVIEW.

`cambiar_estado` (HU-13 · PRO-13):
1. Quien decide debe ser un administrador de la plataforma activo (403).
2. La empresa debe existir (404). Para aprobar se exigen primero los tres documentos (RN-08,
   422), así una empresa con documentos faltantes recibe ese motivo.
3. La solicitud debe estar READY_FOR_REVIEW (409). Al aprobar se asigna el rol
   administrador_empresa al representante (API-I15); su cuenta debe existir (404).
4. Se guarda el estado con las observaciones y se notifica por correo (API-E03). Si el
   correo falla se revierten el estado y el rol, y se responde 503.
"""

import logging
from datetime import date, datetime, timezone
from typing import Protocol

from app.domain.documento import (
    MENSAJE_DOCUMENTOS_INCOMPLETOS,
    MENSAJE_SIN_DOCUMENTOS,
    ArchivoDocumento,
    TipoDocumento,
    documentos_faltantes,
    validar_documento,
)
from app.domain.empresa import (
    HORAS_MINIMAS_ANTELACION_DEFECTO,
    MENSAJE_EMPRESA_NO_DISPONIBLE,
    CambioEstadoEmpresa,
    CambioEstadoEmpresaResponse,
    DecisionEmpresa,
    DocumentoCargado,
    DocumentosEmpresaResponse,
    EmpresaCreate,
    EmpresaPerfilResponse,
    EmpresaResponse,
    EmpresaUpdate,
    EstadoEmpresa,
    PoliticaCancelacionResponse,
    PoliticaCancelacionUpdate,
    puede_cargar_documentos,
    puede_publicar,
)
from app.domain.errores import (
    ConflictoEstado,
    DatosInvalidos,
    ErrorDominio,
    OperacionNoPermitida,
    PrecondicionNoCumplida,
    RecursoDuplicado,
    RecursoNoEncontrado,
    ServicioExternoNoDisponible,
)
from app.domain.imagen import ArchivoImagen, validar_imagenes
from app.domain.usuario import MENSAJE_SIN_PERMISOS, CambioRol, EstadoCuenta, Rol
from app.repository.empresa_repository import EmpresaRepository
from app.repository.usuario_repository import UsuarioRepository
from app.service.almacenamiento_service import AlmacenamientoCloudinary, AlmacenamientoLocal
from app.service.correo_service import Correo, CorreoConsola
from app.service.plantillas_correo import (
    correo_resultado_solicitud_empresa,
    correo_solicitud_empresa_recibida,
)
from app.service.rol_usuario_service import RolUsuarioService

logger = logging.getLogger(__name__)

SUBCARPETA_EMPRESAS = "empresas"


class ServicioCorreo(Protocol):
    def enviar(self, correo: Correo) -> None: ...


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
        self._correo = correo or CorreoConsola()
        self._usuarios = usuarios
        self._servicio_roles = servicio_roles

    def registrar(self, datos: EmpresaCreate) -> EmpresaResponse:
        """RN-06: registra NIT único, asigna PENDING_APPROVAL y confirma por correo."""
        if self._repositorio.obtener_por_nit(datos.nit) is not None:
            raise RecursoDuplicado("El NIT ya se encuentra registrado", {"nit": datos.nit})

        empresa = self._repositorio.crear({**datos.model_dump(), "estado": EstadoEmpresa.PENDING_APPROVAL})
        if empresa is None:
            raise RecursoDuplicado("El NIT ya se encuentra registrado", {"nit": datos.nit})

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

    def obtener(self, empresa_id: int) -> dict:
        empresa = self._repositorio.obtener_por_id(empresa_id)
        if empresa is None:
            raise RecursoNoEncontrado("La empresa no existe", {"empresa_id": empresa_id})
        return empresa

    def listar(self) -> list[EmpresaResponse]:
        return [EmpresaResponse.model_validate(empresa) for empresa in self._repositorio.listar()]

    def cargar_documentos(
        self, empresa_id: int, archivos: dict[TipoDocumento, ArchivoDocumento]
    ) -> DocumentosEmpresaResponse:
        """HU-12: guarda los documentos legales y marca la solicitud lista para revisión."""
        empresa = self.obtener(empresa_id)
        estado = EstadoEmpresa(empresa["estado"])
        if not puede_cargar_documentos(estado):
            raise ConflictoEstado(
                "La empresa ya está aprobada, no necesita cargar documentos",
                {"empresa_id": empresa_id, "estado": estado.value},
            )
        if not archivos:
            raise DatosInvalidos(MENSAJE_SIN_DOCUMENTOS, {"empresa_id": empresa_id})
        for tipo, archivo in archivos.items():
            validar_documento(archivo, tipo, empresa_id)
        if self._almacenamiento is None:
            raise ServicioExternoNoDisponible(
                "El almacenamiento de documentos no está disponible", {"empresa_id": empresa_id}
            )

        nuevos = self._subir_documentos(empresa_id, archivos)
        anteriores = empresa.get("documentos_legales") or {}
        actualizada = self._repositorio.guardar_documentos_legales(empresa_id, nuevos)
        for tipo in nuevos:
            if anteriores.get(tipo):
                self._borrar_archivo_sin_fallar(anteriores[tipo]["identificador"])

        documentos = actualizada["documentos_legales"]
        if not documentos_faltantes(documentos) and estado != EstadoEmpresa.READY_FOR_REVIEW:
            estado = EstadoEmpresa.READY_FOR_REVIEW
            self._repositorio.actualizar(empresa_id, {"estado": estado})

        return DocumentosEmpresaResponse(
            empresa_id=empresa_id,
            documentos=[
                DocumentoCargado(tipo=tipo, url=documentos[tipo.value]["url"])
                for tipo in TipoDocumento
                if documentos.get(tipo.value)
            ],
            estado_solicitud=estado,
        )

    def _subir_documentos(self, empresa_id: int, archivos: dict[TipoDocumento, ArchivoDocumento]) -> dict:
        """Sube todos los archivos; si uno falla, borra los que ya se habían subido."""
        subidos: dict[str, dict] = {}
        try:
            for tipo, archivo in archivos.items():
                guardado = self._almacenamiento.guardar(archivo, f"{SUBCARPETA_EMPRESAS}/{empresa_id}/documentos")
                subidos[tipo.value] = {
                    "nombre_archivo": archivo.nombre,
                    "url": guardado.url,
                    "identificador": guardado.identificador,
                    "fecha_carga": datetime.now(timezone.utc),
                }
        except ServicioExternoNoDisponible:
            for documento in subidos.values():
                self._borrar_archivo_sin_fallar(documento["identificador"])
            raise
        return subidos

    def cambiar_estado(
        self, empresa_id: int, datos: CambioEstadoEmpresa, administrador_id: int
    ) -> CambioEstadoEmpresaResponse:
        """HU-13: aprueba o rechaza una solicitud lista para revisión. El administrador sale del token."""
        self._verificar_administrador(administrador_id, empresa_id)
        empresa = self.obtener(empresa_id)
        estado_actual = EstadoEmpresa(empresa["estado"])
        aprobar = datos.decision == DecisionEmpresa.APROBAR
        if aprobar and estado_actual != EstadoEmpresa.APPROVED:
            faltantes = documentos_faltantes(empresa.get("documentos_legales") or {})
            if faltantes:
                raise PrecondicionNoCumplida(
                    MENSAJE_DOCUMENTOS_INCOMPLETOS,
                    {"empresa_id": empresa_id, "documentos_faltantes": faltantes},
                )
        if estado_actual != EstadoEmpresa.READY_FOR_REVIEW:
            raise ConflictoEstado(
                "La empresa no se encuentra lista para revisión",
                {"empresa_id": empresa_id, "estado": estado_actual.value},
            )

        representante, respaldo_rol = None, None
        if aprobar:
            representante, respaldo_rol = self._asignar_rol_representante(empresa, administrador_id)

        nuevo_estado = EstadoEmpresa.APPROVED if aprobar else EstadoEmpresa.REJECTED
        self._repositorio.actualizar_estado_y_observaciones(empresa_id, nuevo_estado, datos.observaciones)

        correo = correo_resultado_solicitud_empresa(
            empresa["correo_representante"],
            empresa["representante"],
            empresa["razon_social"],
            aprobar,
            datos.observaciones,
        )
        try:
            self._correo.enviar(correo)
        except ServicioExternoNoDisponible:
            self._repositorio.actualizar_estado_y_observaciones(
                empresa_id, estado_actual, empresa.get("observaciones")
            )
            if respaldo_rol is not None:
                self._usuarios.actualizar(representante["usuario_id"], respaldo_rol)
            raise

        return CambioEstadoEmpresaResponse(
            empresa_id=empresa_id,
            razon_social=empresa["razon_social"],
            estado=nuevo_estado,
            observaciones=datos.observaciones,
            rol_asignado=Rol.ADMINISTRADOR_EMPRESA.value if aprobar else None,
        )

    def _verificar_administrador(self, administrador_id: int, empresa_id: int) -> None:
        """Solo un administrador de la plataforma con la cuenta activa revisa empresas."""
        if self._usuarios is None or self._servicio_roles is None:
            raise ServicioExternoNoDisponible(
                "El servicio de usuarios no está disponible", {"empresa_id": empresa_id}
            )
        administrador = self._usuarios.obtener_por_id(administrador_id)
        if (
            administrador is None
            or administrador["rol"] != Rol.ADMINISTRADOR_PLATAFORMA
            or administrador["estado"] != EstadoCuenta.ACTIVE
        ):
            raise OperacionNoPermitida(
                MENSAJE_SIN_PERMISOS, {"empresa_id": empresa_id, "administrador_id": administrador_id}
            )

    def _asignar_rol_representante(self, empresa: dict, administrador_id: int) -> tuple[dict, dict | None]:
        """API-I15: el representante pasa a administrador_empresa.

        Devuelve la cuenta y su rol anterior, para revertirlo si luego falla el correo.
        Si ya tenía el rol no hay nada que revertir.
        """
        correo = empresa["correo_representante"]
        representante = self._usuarios.obtener_por_correo(correo)
        if representante is None:
            raise RecursoNoEncontrado(
                "No existe una cuenta registrada para el representante de la empresa",
                {"empresa_id": empresa["empresa_id"], "correo_representante": correo},
            )
        if representante["rol"] == Rol.ADMINISTRADOR_EMPRESA:
            return representante, None

        respaldo = {"rol": representante["rol"], "historial_rol": representante.get("historial_rol", [])}
        self._servicio_roles.cambiar_rol(
            representante["usuario_id"],
            CambioRol(rol=Rol.ADMINISTRADOR_EMPRESA),
            administrador_id,
        )
        return representante, respaldo

    def actualizar_perfil(
        self, empresa_id: int, datos: EmpresaUpdate, logo: ArchivoImagen | None
    ) -> EmpresaPerfilResponse:
        """HU-14: edita descripción, contacto y logo. El NIT y la razón social no cambian (RN-06)."""
        empresa = self.obtener(empresa_id)

        if datos.nit is not None and datos.nit.strip() != empresa["nit"]:
            raise DatosInvalidos("El NIT de la empresa no se puede modificar", {"empresa_id": empresa_id})
        if datos.razon_social is not None and " ".join(datos.razon_social.split()) != empresa["razon_social"]:
            raise DatosInvalidos(
                "La razón social de la empresa no se puede modificar", {"empresa_id": empresa_id}
            )

        cambios = datos.model_dump(exclude_none=True, exclude={"nit", "razon_social"})
        if not cambios and logo is None:
            raise DatosInvalidos(
                "Debe enviar al menos un campo o un logo para actualizar", {"empresa_id": empresa_id}
            )

        logo_anterior = None
        if logo is not None:
            validar_imagenes([logo], obligatorio=True, recurso="logo")
            if self._almacenamiento is None:
                raise ServicioExternoNoDisponible(
                    "El almacenamiento de imágenes no está disponible", {"empresa_id": empresa_id}
                )
            guardado = self._almacenamiento.guardar(logo, f"{SUBCARPETA_EMPRESAS}/{empresa_id}")
            cambios["logo"] = vars(guardado)
            logo_anterior = empresa.get("logo")

        actualizada = self._repositorio.actualizar(empresa_id, cambios)
        if logo_anterior:
            self._borrar_archivo_sin_fallar(logo_anterior["identificador"])
        return self._a_perfil(actualizada)

    def _borrar_archivo_sin_fallar(self, identificador: str) -> None:
        """Borra un archivo reemplazado. Si falla, solo se registra: el cambio ya quedó guardado."""
        try:
            self._almacenamiento.eliminar(identificador)
        except ErrorDominio:
            logger.warning("No se pudo borrar el archivo anterior %s", identificador)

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

    def obtener_publica(self, empresa_id: int) -> dict:
        """HU-15: una empresa que no existe o no está aprobada no se muestra al público (RN-07)."""
        empresa = self._repositorio.obtener_por_id(empresa_id)
        if empresa is None or not puede_publicar(empresa["estado"]):
            raise RecursoNoEncontrado(MENSAJE_EMPRESA_NO_DISPONIBLE, {"empresa_id": empresa_id})
        return empresa

    def verificar_aprobada(self, empresa_id: int) -> dict:
        """RN-07: lanza 403 si la empresa no está aprobada para publicar."""
        empresa = self.obtener(empresa_id)
        estado = EstadoEmpresa(empresa["estado"])
        if not puede_publicar(estado):
            raise OperacionNoPermitida(
                "La empresa no está aprobada para publicar en la plataforma",
                {"empresa_id": empresa_id, "estado": estado.value},
            )
        return empresa

    def esta_aprobada(self, empresa_id: int) -> bool:
        """RN-14: la búsqueda solo muestra sedes de empresas aprobadas."""
        empresa = self._repositorio.obtener_por_id(empresa_id)
        return empresa is not None and puede_publicar(empresa["estado"])

    def configurar_politica_cancelacion(
        self, empresa_id: int, datos: PoliticaCancelacionUpdate
    ) -> PoliticaCancelacionResponse:
        """RN-24: guarda la política para toda la empresa. Solo empresas aprobadas (RN-07)."""
        self.verificar_aprobada(empresa_id)
        politica = {
            "horas_minimas_antelacion": datos.horas_minimas_antelacion,
            "vigente_desde": date.today(),
        }
        self._repositorio.actualizar(empresa_id, {"politica_cancelacion": politica})
        return PoliticaCancelacionResponse(empresa_id=empresa_id, **politica)

    def obtener_politica_cancelacion(self, empresa_id: int) -> PoliticaCancelacionResponse:
        """API-I02: política vigente; si la empresa no ha configurado una, aplica 24 horas."""
        empresa = self.obtener(empresa_id)
        politica = empresa.get("politica_cancelacion") or {
            "horas_minimas_antelacion": HORAS_MINIMAS_ANTELACION_DEFECTO,
            "vigente_desde": None,
        }
        return PoliticaCancelacionResponse(empresa_id=empresa_id, **politica)

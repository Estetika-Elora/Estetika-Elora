"""Servicio de autorización: identifica al usuario del token y revisa sus permisos según cada HU.

`autenticar` (todas las rutas protegidas):
1. El token debe tener firma válida y no estar vencido (401).
2. La cuenta del token debe existir y estar ACTIVE (403 si está suspendida, HU-07). Cada ruta
   puede dar su propio mensaje para la cuenta suspendida (p. ej. HU-37 al reservar).
3. El token no puede ser anterior a la suspensión de la cuenta (401, HU-07): así las sesiones
   abiertas antes de suspenderla dejan de valer aunque la cuenta se reactive.
El rol se lee de la cuenta guardada y no del token, para que un cambio de rol (HU-06) aplique
de inmediato.

Permisos:
- `verificar_rol`: el rol de la cuenta debe estar entre los permitidos por la HU (403).
- `verificar_mismo_usuario`: un usuario solo consulta o cambia sus propios datos (403).
- Un administrador de empresa solo actúa sobre su empresa: la aprobada cuyo correo del
  representante es el de su cuenta (HU-11, HU-13). Las sedes, servicios, productos y
  reservas se ubican por la empresa a la que pertenecen (403).
- `verificar_representante` (HU-12): quien carga los documentos es el representante de la
  empresa, con cualquier rol, porque antes de la aprobación su cuenta todavía es «usuario».
Si el recurso no existe no se responde 403: lo resuelve el servicio de la HU con su 404.
"""

from app.domain.auth import (
    MENSAJE_CUENTA_NO_ACTIVA,
    MENSAJE_SESION_INVALIDADA,
    MENSAJE_TOKEN_INVALIDO,
    MENSAJE_TOKEN_REQUERIDO,
    token_anterior_a,
)
from app.domain.empresa import EstadoEmpresa
from app.domain.errores import CredencialesInvalidas, OperacionNoPermitida
from app.domain.usuario import MENSAJE_SIN_PERMISOS, EstadoCuenta, Rol
from app.repository.empresa_repository import EmpresaRepository
from app.repository.producto_repository import ProductoRepository
from app.repository.reserva_repository import ReservaRepository
from app.repository.sede_repository import SedeRepository
from app.repository.servicio_repository import ServicioRepository
from app.repository.usuario_repository import UsuarioRepository
from app.service import seguridad_service


class AutorizacionService:
    def __init__(
        self,
        secreto: str,
        usuarios: UsuarioRepository,
        empresas: EmpresaRepository,
        sedes: SedeRepository,
        servicios: ServicioRepository,
        productos: ProductoRepository,
        reservas: ReservaRepository,
    ) -> None:
        self._secreto = secreto
        self._usuarios = usuarios
        self._empresas = empresas
        self._sedes = sedes
        self._servicios = servicios
        self._productos = productos
        self._reservas = reservas

    def autenticar(self, token: str | None, mensaje_cuenta_no_activa: str = MENSAJE_CUENTA_NO_ACTIVA) -> dict:
        if not token:
            raise CredencialesInvalidas(MENSAJE_TOKEN_REQUERIDO, {})
        contenido = seguridad_service.leer_token_acceso(token, self._secreto)
        if contenido is None or not str(contenido["sub"]).isdigit():
            raise CredencialesInvalidas(MENSAJE_TOKEN_INVALIDO, {})

        usuario = self._usuarios.obtener_por_id(int(contenido["sub"]))
        if usuario is None:
            raise CredencialesInvalidas(MENSAJE_TOKEN_INVALIDO, {})
        if usuario["estado"] != EstadoCuenta.ACTIVE:
            raise OperacionNoPermitida(mensaje_cuenta_no_activa, {"usuario_id": usuario["usuario_id"]})
        if token_anterior_a(contenido["iat"], usuario.get("sesiones_invalidadas_en")):
            raise CredencialesInvalidas(MENSAJE_SESION_INVALIDADA, {})
        return usuario

    @staticmethod
    def verificar_rol(usuario: dict, roles: tuple[Rol, ...], mensaje: str = MENSAJE_SIN_PERMISOS) -> None:
        if usuario["rol"] not in roles:
            raise OperacionNoPermitida(mensaje, {"usuario_id": usuario["usuario_id"], "rol": usuario["rol"].value})

    @staticmethod
    def verificar_mismo_usuario(usuario: dict, usuario_id: int, mensaje: str = MENSAJE_SIN_PERMISOS) -> None:
        if usuario["usuario_id"] != usuario_id:
            raise OperacionNoPermitida(mensaje, {"usuario_id": usuario_id})

    def empresas_del_usuario(self, usuario: dict) -> set[int]:
        """Empresas aprobadas que administra la cuenta (por el correo del representante)."""
        if usuario["rol"] != Rol.ADMINISTRADOR_EMPRESA:
            return set()
        return {
            e["empresa_id"]
            for e in self._empresas.listar()
            if e["correo_representante"] == usuario["correo"] and e["estado"] == EstadoEmpresa.APPROVED
        }

    def verificar_empresa(self, usuario: dict, empresa_id: int) -> None:
        if self._empresas.obtener_por_id(empresa_id) is None:
            return
        if empresa_id not in self.empresas_del_usuario(usuario):
            raise OperacionNoPermitida(MENSAJE_SIN_PERMISOS, {"empresa_id": empresa_id})

    def verificar_representante(self, usuario: dict, empresa_id: int) -> None:
        empresa = self._empresas.obtener_por_id(empresa_id)
        if empresa is not None and empresa["correo_representante"] != usuario["correo"]:
            raise OperacionNoPermitida(MENSAJE_SIN_PERMISOS, {"empresa_id": empresa_id})

    def verificar_sede(self, usuario: dict, sede_id: int) -> None:
        sede = self._sedes.obtener_por_id(sede_id)
        if sede is not None:
            self._verificar_dueno(usuario, sede["empresa_id"], {"sede_id": sede_id})

    def verificar_servicio(self, usuario: dict, servicio_id: int) -> None:
        servicio = self._servicios.obtener_por_id(servicio_id)
        if servicio is not None:
            self._verificar_dueno(usuario, servicio["empresa_id"], {"servicio_id": servicio_id})

    def verificar_producto(self, usuario: dict, producto_id: int) -> None:
        producto = self._productos.obtener_por_id(producto_id)
        if producto is not None:
            self._verificar_dueno(usuario, producto["empresa_id"], {"producto_id": producto_id})

    def verificar_reserva_de_empresa(self, usuario: dict, reserva_id: int) -> None:
        reserva = self._reservas.obtener_por_id(reserva_id)
        if reserva is None:
            return
        sede = self._sedes.obtener_por_id(reserva["sede_id"])
        empresa_id = sede["empresa_id"] if sede is not None else None
        self._verificar_dueno(usuario, empresa_id, {"reserva_id": reserva_id})

    def _verificar_dueno(self, usuario: dict, empresa_id: int | None, data: dict) -> None:
        if empresa_id not in self.empresas_del_usuario(usuario):
            raise OperacionNoPermitida(MENSAJE_SIN_PERMISOS, data)

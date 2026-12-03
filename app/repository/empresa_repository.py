"""Repositorio de empresas en memoria.

Mantiene la interfaz utilizada por los módulos de sedes y productos.
Los datos se pierden al reiniciar el servidor.

Datos semilla necesarios para las HU de sedes, productos y la aprobación de empresas:
- Empresa 18: aprobada, con la que se crean sedes, servicios y productos.
- Empresa 19: pendiente de aprobación y sin documentos, para cargar documentos (HU-12)
  y revisarla (HU-13).
"""

import copy
import threading

from app.domain.empresa import EstadoEmpresa

_DOCUMENTOS_LEGALES_VACIOS = {
    "rut": None,
    "camara_comercio": None,
    "permiso_sanitario": None,
}


class EmpresaRepository:
    def __init__(self) -> None:
        self._empresas: list[dict] = [
            {
                "empresa_id": 18,
                "nit": "900456789-1",
                "razon_social": "Elora Spa S.A.S.",
                "categoria": "Spa y estética",
                "representante": "Administración Elora",
                "correo_representante": "administracion@eloraspa.com",
                "estado": EstadoEmpresa.APPROVED,
                "documentos_legales": copy.deepcopy(_DOCUMENTOS_LEGALES_VACIOS),
                "observaciones": None,
            },
            {
                "empresa_id": 19,
                "nit": "901234567-3",
                "razon_social": "Belleza Natural S.A.S.",
                "categoria": "Estética",
                "representante": "Representante Belleza Natural",
                "correo_representante": "representante@bellezanatural.com",
                "estado": EstadoEmpresa.PENDING_APPROVAL,
                "documentos_legales": copy.deepcopy(_DOCUMENTOS_LEGALES_VACIOS),
                "observaciones": None,
            },
        ]
        self._siguiente_id = max(e["empresa_id"] for e in self._empresas) + 1
        self._candado = threading.RLock()

    def obtener_por_id(self, empresa_id: int) -> dict | None:
        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    return copy.deepcopy(empresa)
        return None

    def listar(self) -> list[dict]:
        with self._candado:
            return copy.deepcopy(self._empresas)

    def obtener_por_nit(self, nit: str) -> dict | None:
        with self._candado:
            for empresa in self._empresas:
                if empresa["nit"] == nit:
                    return copy.deepcopy(empresa)
        return None

    def crear(self, datos: dict) -> dict | None:
        """Crea la empresa; devuelve None si el NIT ya existe (restricción de unicidad)."""
        with self._candado:
            if any(empresa["nit"] == datos["nit"] for empresa in self._empresas):
                return None
            nueva_empresa = {
                "documentos_legales": copy.deepcopy(_DOCUMENTOS_LEGALES_VACIOS),
                "observaciones": None,
                **copy.deepcopy(datos),
                "empresa_id": self._siguiente_id,
            }
            self._empresas.append(nueva_empresa)
            self._siguiente_id += 1
            return copy.deepcopy(nueva_empresa)

    def actualizar(self, empresa_id: int, cambios: dict) -> dict | None:
        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    empresa.update(copy.deepcopy(cambios))
                    return copy.deepcopy(empresa)
        return None

    def obtener_documentos_legales(self, empresa_id: int) -> dict | None:
        """Documentos legales de la empresa: tipo -> datos del archivo, o None si falta."""
        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    return copy.deepcopy(empresa.get("documentos_legales", _DOCUMENTOS_LEGALES_VACIOS))
        return None

    def guardar_documentos_legales(self, empresa_id: int, documentos: dict) -> dict | None:
        """Reemplaza solo los documentos recibidos y conserva los demás."""
        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    empresa["documentos_legales"] = {
                        **copy.deepcopy(_DOCUMENTOS_LEGALES_VACIOS),
                        **empresa.get("documentos_legales", {}),
                        **copy.deepcopy(documentos),
                    }
                    return copy.deepcopy(empresa)
        return None

    def actualizar_estado_y_observaciones(
        self, empresa_id: int, estado: EstadoEmpresa, observaciones: str | None
    ) -> dict | None:
        """Actualiza el estado y las observaciones en una sola operación."""
        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    empresa["estado"] = estado
                    empresa["observaciones"] = observaciones
                    return copy.deepcopy(empresa)
        return None

    def eliminar(self, empresa_id: int) -> dict | None:
        """Elimina una empresa creada si debe revertirse una operación fallida."""
        with self._candado:
            for indice, empresa in enumerate(self._empresas):
                if empresa["empresa_id"] == empresa_id:
                    return copy.deepcopy(self._empresas.pop(indice))
        return None


empresa_repository = EmpresaRepository()

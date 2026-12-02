
"""Repositorio de empresas en memoria.

Mantiene la interfaz utilizada por los módulos de sedes y productos.
Los datos se pierden al reiniciar el servidor.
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
        # Datos semilla necesarios para las HU de sedes y productos.
        self._empresas: list[dict] = [
            {
                "empresa_id": 18,
                "nit": "900456789-1",
                "razon_social": "Elora Spa S.A.S.",
                "categoria": "Spa y estética",
                "representante": "Administración Elora",
                "estado": EstadoEmpresa.APPROVED,
                "documentos_legales": copy.deepcopy(
                    _DOCUMENTOS_LEGALES_VACIOS
                ),
                "observaciones": None,
            },
            {
                "empresa_id": 19,
                "nit": "901234567-3",
                "razon_social": "Belleza Natural S.A.S.",
                "categoria": "Estética",
                "representante": "Representante Belleza Natural",
                "estado": EstadoEmpresa.PENDING_APPROVAL,
                "documentos_legales": copy.deepcopy(
                    _DOCUMENTOS_LEGALES_VACIOS
                ),
                "observaciones": None,
            },
        ]

        self._siguiente_id = max(
            e["empresa_id"] for e in self._empresas
        ) + 1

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
        """Crea una empresa y evita registrar NIT duplicados."""

        with self._candado:
            if any(
                empresa["nit"] == datos["nit"]
                for empresa in self._empresas
            ):
                return None

            nueva_empresa = {
                **copy.deepcopy(datos),
                "empresa_id": self._siguiente_id,
            }

            if nueva_empresa.get("documentos_legales") is None:
                nueva_empresa["documentos_legales"] = copy.deepcopy(
                    _DOCUMENTOS_LEGALES_VACIOS
                )

            nueva_empresa.setdefault("observaciones", None)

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
        """Consulta los documentos legales de una empresa."""

        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    return copy.deepcopy(
                        empresa.get(
                            "documentos_legales",
                            _DOCUMENTOS_LEGALES_VACIOS,
                        )
                    )
        return None

    def guardar_documentos_legales(
        self, empresa_id: int, documentos: dict
    ) -> dict | None:
        """Almacena los documentos legales de una empresa."""

        with self._candado:
            for empresa in self._empresas:
                if empresa["empresa_id"] == empresa_id:
                    documentos_completos = {
                        **copy.deepcopy(_DOCUMENTOS_LEGALES_VACIOS),
                        **copy.deepcopy(documentos),
                    }

                    empresa["documentos_legales"] = documentos_completos

                    return copy.deepcopy(documentos_completos)

        return None

    def actualizar_estado_y_observaciones(
        self,
        empresa_id: int,
        estado: EstadoEmpresa,
        observaciones: str | None,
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
        """Elimina una empresa si debe revertirse una operación fallida."""

        with self._candado:
            for indice, empresa in enumerate(self._empresas):
                if empresa["empresa_id"] == empresa_id:
                    eliminada = self._empresas.pop(indice)
                    return copy.deepcopy(eliminada)

        return None


# Instancia única compartida por toda la aplicación.
empresa_repository = EmpresaRepository()

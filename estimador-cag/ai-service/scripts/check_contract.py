"""Verificación del contrato business-backend <-> ai-service (Sesión 15).

Compara las rutas que el backend de negocio declara consumir (el JSON de
``docs/contract/business-backend-consumed-routes.json``) contra las rutas que la
app FastAPI realmente expone. Una ruta del contrato que no exista en la app es
una rotura de contrato: el cliente llamaría a un endpoint muerto.

Uso:

    uv run python scripts/check_contract.py

Sale con código 0 si el contrato se cumple y 1 si hay rutas huérfanas.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONTRACT_PATH = ROOT.parent / "docs" / "contract" / "business-backend-consumed-routes.json"


def _normalize(path: str) -> str:
    """Normaliza un path con parámetros a su forma comparativa.

    FastAPI registra ``{estimation_id}``; el contrato usa el mismo estilo, así
    que normalizar es solo defensivo por si alguien escribe ``:estimation_id``.
    """
    return path.replace(":id}", "}").replace(":id/", "{id}/")


def collect_app_routes(app: Any) -> set[tuple[str, str]]:
    """Conjunto (método, path) de las rutas registradas en la app FastAPI.

    Usa el esquema OpenAPI resuelto (``app.openapi()``) en lugar de recorrer
    ``app.routes`` a mano: en FastAPI reciente los routers incluidos se envuelven
    en ``_IncludedRouter`` y no exponen ``path``/``methods`` en el nivel raíz.
    """
    schema = app.openapi()
    routes: set[tuple[str, str]] = set()
    for path, operations in schema.get("paths", {}).items():
        for method in operations:
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                routes.add((method.upper(), path))
    return routes


def main() -> int:
    contract = json.loads(CONTRACT_PATH.read_text())
    routes = contract["routes"]

    from app.main import app

    app_routes = collect_app_routes(app)

    missing: list[str] = []
    for entry in routes:
        method = entry["method"].upper()
        path = _normalize(entry["path"])
        if (method, path) not in app_routes:
            missing.append(f"{method} {path}  (cliente: {entry['client']})")

    if missing:
        print(f"Contrato roto: {len(missing)} ruta(s) consumida(s) no existen en ai-service:")
        for line in missing:
            print(f"  - {line}")
        return 1

    print(f"Contrato OK: {len(routes)} rutas verificadas contra la app FastAPI.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

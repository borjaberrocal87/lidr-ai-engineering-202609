"""Sesión 15 — los fixtures de modos de fallo del Bloque 1, fijados.

``exercises/session-15/failure_modes/`` guarda cinco repros mínimas de lo que se
rompe al contenedorizar el sistema. Son artefactos de enseñanza, así que
necesitan su propio guard: un fixture que pierde su defecto en silencio no
enseña nada, y uno que deriva del fichero real enseña algo falso.

Cada test afirma AMBAS mitades de la lección:

    el fixture roto todavía contiene el defecto
    el fichero real del repo no lo contiene

Sin Docker, sin red, sin dependencia YAML más allá de lo que trae la suite.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml


def _find_project_root() -> Path | None:
    """Raíz del proyecto a efectos de compose: el directorio con docker-compose.yml.

    En el checkout (host) es ``estimador-cag/``. Dentro de la imagen de test no
    hay ``docker-compose.yml`` — el contexto de build es ``./ai-service`` y ese
    fichero (como ``.env.example``) vive un nivel por encima — así que estos
    tests, que inspeccionan ficheros del repo, se saltan en vez de fallar.
    """
    current = Path(__file__).resolve().parent
    for directory in (current, *current.parents):
        if (directory / "docker-compose.yml").exists():
            return directory
    return None


REPO_ROOT = _find_project_root()

# Sin la raíz del proyecto no hay nada que comprobar contra el compose real.
if REPO_ROOT is None:
    pytest.skip(
        "docker-compose.yml no está en el contexto de build (imagen de test): "
        "este test inspecciona ficheros del repo que solo existen en el checkout",
        allow_module_level=True,
    )

SERVICE_ROOT = REPO_ROOT / "ai-service"
FIXTURES = SERVICE_ROOT / "exercises" / "session-15" / "failure_modes"
REAL_COMPOSE = REPO_ROOT / "docker-compose.yml"


def load(name: str) -> str:
    path = FIXTURES / name
    assert path.exists(), f"missing failure-mode fixture: {path}"
    return path.read_text()


def load_yaml(name: str) -> dict:
    return yaml.safe_load(load(name))


@pytest.fixture(scope="module")
def real_compose() -> dict:
    assert REAL_COMPOSE.exists(), f"missing {REAL_COMPOSE}"
    return yaml.safe_load(REAL_COMPOSE.read_text())


def test_all_five_fixtures_are_present() -> None:
    """El material del Bloque 1 está completo."""
    expected = {
        "01-image-does-not-build.Dockerfile",
        "02-wrong-boot-order.yml",
        "03-localhost-vs-service-name.yml",
        "04-ports-leak.yml",
        "05-token-mismatch.env",
        "README.md",
    }
    assert expected <= {p.name for p in FIXTURES.iterdir()}


# --- 1. la imagen no compila ------------------------------------------------ #


def test_broken_dockerfile_copies_source_before_installing_dependencies() -> None:
    content = load("01-image-does-not-build.Dockerfile")
    copy_all = content.index("COPY . .")
    uv_sync = content.index("uv sync")
    assert copy_all < uv_sync, "el fixture debe copiar el código ANTES de instalar"
    # El defecto del contexto de build: rutas escritas como si el contexto fuera
    # la raíz del repo, mientras compose construye con `build: ./ai-service`. Se
    # comprueba sobre las INSTRUCCIONES, no sobre la prosa — el comentario de
    # cabecera explica la trampa y un substring naive casaría con su propia
    # documentación.
    copy_lines = [ln for ln in content.splitlines() if ln.startswith("COPY")]
    assert any("ai-service/" in ln for ln in copy_lines), (
        "el fixture debe referenciar rutas del contexto EQUIVOCADO — ese es el fallo"
    )


def test_the_real_dockerfile_installs_dependencies_first() -> None:
    content = (SERVICE_ROOT / "Dockerfile").read_text()
    uv_sync = content.index("uv sync")
    # Coincide con la INSTRUCCIÓN, no con una grafía exacta. `COPY` admite flags
    # (`--chown`, `--chmod`, `--from`), y fijar el literal "COPY app" hizo que
    # un cambio correcto de Dockerfile fallase un test que solo habla del ORDEN
    # de capas y de nada más. El grupo de flags es opcional, y la ruta fuente
    # debe empezar por `app` (con o sin barra final) — si no, también casaría
    # con `COPY --from=builder /app/.venv`.
    copy_app = re.search(r"^COPY\b(?:\s+--\S+)*\s+app\b", content, re.MULTILINE)
    assert copy_app, "el Dockerfile real debe copiar app/ dentro de la imagen"
    assert uv_sync < copy_app.start(), (
        "la imagen real debe instalar dependencias antes que el código"
    )
    assert "uv.lock" in content
    # Y sus rutas casan con el contexto que compose le da de verdad.
    copy_lines = [ln for ln in content.splitlines() if ln.startswith("COPY")]
    assert not any("ai-service/" in ln for ln in copy_lines), (
        "el Dockerfile real se construye con contexto ./ai-service, así que las "
        "rutas deben ser relativas a él"
    )


def test_the_real_compose_builds_each_service_from_its_own_directory(real_compose: dict) -> None:
    """La otra mitad de la lección del contexto: las rutas de cada Dockerfile
    solo son correctas porque compose le entrega ese directorio como contexto."""
    ai_build = real_compose["services"]["ai-service"]["build"]
    # El servicio IA usa la forma larga (context + target); el target=runtime es
    # load-bearing para la imagen de producción.
    assert ai_build["context"] == "./ai-service"
    assert ai_build.get("target") == "runtime"
    assert real_compose["services"]["business-backend"]["build"] == "./business-backend"


# --- 2. orden de arranque --------------------------------------------------- #


def test_broken_compose_waits_for_creation_not_readiness() -> None:
    depends = load_yaml("02-wrong-boot-order.yml")["services"]["business-backend"]["depends_on"]
    # La forma de lista es el defecto: no lleva condición.
    assert isinstance(depends, list)


def test_the_real_compose_waits_for_health(real_compose: dict) -> None:
    depends = real_compose["services"]["business-backend"]["depends_on"]
    assert isinstance(depends, dict)
    for service, spec in depends.items():
        assert spec["condition"] == "service_healthy", service
    # Y toda dependencia que espera define de verdad un healthcheck, o la
    # condición jamás podría cumplirse.
    for service in depends:
        assert "healthcheck" in real_compose["services"][service], service


# --- 3. localhost vs nombre de servicio ------------------------------------- #


def test_broken_compose_points_the_client_at_localhost() -> None:
    env = load_yaml("03-localhost-vs-service-name.yml")["services"]["business-backend"][
        "environment"
    ]
    assert "localhost" in env["ESTIMATOR_API_BASE_URL"]


def test_the_real_compose_uses_the_service_name(real_compose: dict) -> None:
    url = real_compose["services"]["business-backend"]["environment"]["ESTIMATOR_API_BASE_URL"]
    assert url == "http://ai-service:8000"
    assert "localhost" not in url


# --- 4. la frontera --------------------------------------------------------- #


def test_broken_compose_publishes_the_ai_service_port() -> None:
    assert "ports" in load_yaml("04-ports-leak.yml")["services"]["ai-service"]


def test_the_real_compose_publishes_only_the_business_backend(real_compose: dict) -> None:
    """La propiedad de seguridad de toda la sesión, como aserción.

    No "el servicio IA no tiene ports" sino "NADA salvo el backend de negocio
    tiene ports" — una fuga en la base vectorial sería igual de grave.
    """
    published = {
        name: spec["ports"] for name, spec in real_compose["services"].items() if spec.get("ports")
    }
    assert set(published) == {"business-backend"}, f"publicados inesperadamente: {published}"


# --- 5. el token ------------------------------------------------------------ #


def test_broken_env_has_two_different_token_values() -> None:
    lines = dict(
        line.split("=", 1)
        for line in load("05-token-mismatch.env").splitlines()
        if "=" in line and not line.startswith("#")
    )
    assert lines["AI_SERVICE_TOKEN"] != lines["BUSINESS_BACKEND_AI_SERVICE_TOKEN"]


def test_the_real_env_example_declares_one_shared_token() -> None:
    """Ambos servicios leen la MISMA variable del MISMO .env raíz — que es lo que
    hace imposible un desajuste en la configuración real."""
    content = (REPO_ROOT / ".env.example").read_text()
    assert content.count("\nAI_SERVICE_TOKEN=") == 1

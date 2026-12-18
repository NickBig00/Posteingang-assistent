"""Container and deployment files (ROADMAP_pilot P4): consistency checks without Docker.

The full stack (`docker compose up` with Caddy and HTTPS) was tested manually; these tests
keep the files consistent with the application so a later change cannot silently break them.
"""

import re
from pathlib import Path

import pytest
import yaml

from app.core.config import PROJECT_ROOT
from app.core.production import production_problems

DOCKERFILE = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load((PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
CADDYFILE = (PROJECT_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
GUIDE = (PROJECT_ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
GITIGNORE = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")


def _dockerfile_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for block in re.findall(r"^ENV (.+?)(?<!\\)$", DOCKERFILE, flags=re.M | re.S):
        for name, value in re.findall(r"(\w+)=(\S+)", block.replace("\\\n", " ")):
            env[name] = value.strip('"')
    return env


# --- image ---


def test_image_runs_as_unprivileged_user_with_healthcheck() -> None:
    assert re.search(r"^USER app$", DOCKERFILE, flags=re.M)
    assert "HEALTHCHECK" in DOCKERFILE
    assert "http://localhost:8000/health" in DOCKERFILE


def test_image_starts_uvicorn_behind_the_proxy_without_reload() -> None:
    cmd = re.search(r"^CMD (.+)$", DOCKERFILE, flags=re.M)
    assert cmd is not None
    assert "--proxy-headers" in cmd.group(1)
    assert "--reload" not in cmd.group(1)


def test_image_is_in_production_mode_and_stores_data_outside_the_code() -> None:
    env = _dockerfile_env()
    assert env["APP_ENV"] == "production"
    assert env["DATABASE_URL"].startswith("sqlite:////data/")
    assert env["STORAGE_DIR"].startswith("/data/")
    assert env["BRAND_PROFILES_DIR"] == "/profiles"
    assert env["POSTEINGANG_NO_DOTENV"] == "1"


def test_image_dependencies_follow_the_lock_file() -> None:
    assert "uv sync --locked --no-dev" in DOCKERFILE


def test_image_contains_no_secrets_tests_or_sample_data() -> None:
    lines = [line.strip() for line in DOCKERIGNORE.splitlines() if line.strip()]
    assert lines[0 if not lines[0].startswith("#") else 1] == "*"  # allow-list
    allowed = {line[1:].rstrip("/") for line in lines if line.startswith("!")}
    assert allowed == {
        "pyproject.toml",
        "uv.lock",
        "alembic.ini",
        "migrations",
        "prompts",
        "profiles",
        "app",
    }
    for copied in re.findall(r"^COPY (?!--)(\S+)", DOCKERFILE, flags=re.M):
        assert copied in allowed, copied


@pytest.mark.parametrize("path", ["app", "migrations", "prompts", "profiles", "alembic.ini"])
def test_runtime_files_exist(path: str) -> None:
    assert (PROJECT_ROOT / path).exists()


# --- compose ---


def test_compose_has_app_and_caddy_with_persistent_volumes() -> None:
    services = COMPOSE["services"]
    assert set(services) == {"app", "caddy"}
    app_volumes = services["app"]["volumes"]
    assert "app-data:/data" in app_volumes
    assert any(v.endswith(":/profiles:ro") for v in app_volumes)
    caddy_volumes = services["caddy"]["volumes"]
    assert "caddy-data:/data" in caddy_volumes
    assert set(COMPOSE["volumes"]) == {"app-data", "caddy-data", "caddy-config"}


def test_only_caddy_publishes_ports() -> None:
    services = COMPOSE["services"]
    assert "ports" not in services["app"]
    published = {p.split(":")[0] for p in services["caddy"]["ports"]}
    assert published == {"80", "443"}


def test_caddy_waits_for_a_healthy_app() -> None:
    assert COMPOSE["services"]["caddy"]["depends_on"]["app"]["condition"] == "service_healthy"


def test_compose_paths_match_the_image_and_pass_the_production_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = COMPOSE["services"]["app"]["environment"]
    image_env = _dockerfile_env()
    for name in ("DATABASE_URL", "STORAGE_DIR", "BRAND_PROFILES_DIR"):
        assert environment[name] == image_env[name], name
    assert environment["ALLOWED_HOSTS"].startswith("${DOMAIN")

    # The container paths are outside the program directory, as the start-up check demands.
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "kunde.yaml").write_text("name: fiktiv\n", encoding="utf-8")
    settings = {
        "APP_ENV": "production",
        "MODULES": "social",
        "ALLOWED_HOSTS": "social.example.invalid",
        "DATABASE_URL": environment["DATABASE_URL"],
        "STORAGE_DIR": environment["STORAGE_DIR"],
        "BRAND_PROFILES_DIR": str(profiles),
        "BRAND_PROFILE": "kunde",
        "LLM_PROVIDER": "anthropic",
        "LLM_MODEL": "modell-test",
        "ANTHROPIC_API_KEY": "sk-ant-test-0000",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    assert production_problems(["social"]) == []


def test_env_file_and_brand_profiles_stay_out_of_git() -> None:
    assert COMPOSE["services"]["app"]["env_file"] == ["${ENV_FILE:-.env.production}"]
    assert ".env.*" in GITIGNORE.splitlines()
    assert "deploy/profiles/*.yaml" in GITIGNORE


def test_caddy_serves_the_configured_domain_with_security_headers() -> None:
    assert CADDYFILE.lstrip().startswith("#")
    assert "{$DOMAIN} {" in CADDYFILE
    assert "reverse_proxy app:8000" in CADDYFILE
    for header in ("Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options"):
        assert header in CADDYFILE


# --- guide ---


@pytest.mark.parametrize(
    "step",
    [
        "PasswordAuthentication no",
        "PermitRootLogin no",
        "ufw default deny incoming",
        "ufw allow 22/tcp",
        "ufw allow 80/tcp",
        "ufw allow 443/tcp",
        "unattended-upgrades",
        "docker-compose-plugin",
        "A-Eintrag",
        "config-check",
        "db-upgrade",
        "docker compose up -d --wait",
        "user-create",
        "--role admin",
        "chmod 600 /srv/posteingang/.env.production",
    ],
)
def test_guide_covers_every_step(step: str) -> None:
    assert step in GUIDE


def test_guide_uses_only_placeholders() -> None:
    hosts = set(re.findall(r"\b[a-z0-9.-]+\.(?:de|com|net|org|io)\b", GUIDE))
    # Package names and official sources only; the installation itself uses placeholders.
    allowed = {"download.docker.com", "github.com", "docker.io", "containerd.io", "restic.net"}
    # Microsoft 365 (M16): fixed endpoints of the sign-in and the documentation.
    allowed |= {"outlook.office365.com", "login.microsoftonline.com", "learn.microsoft.com"}
    assert hosts <= allowed, hosts - allowed
    addresses = set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", GUIDE))
    assert addresses <= {"0.0.0.0"}, addresses  # noqa: S104 - only the "any" address

"""Production configuration (ROADMAP_pilot P3): module switch, start-up check, host check."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session

import app.main as main_module
from app import cli as top_cli
from app.core.config import PROJECT_ROOT
from app.core.db import get_session
from app.core.production import (
    ProductionConfigError,
    demo_features_enabled,
    is_production,
    production_problems,
    require_production_config,
)
from app.core.users import Role
from app.inbox import cli as inbox_cli
from tests.conftest import TEST_USER, add_test_user, login_client

ENV_FILE = PROJECT_ROOT / ".env.production.example"
# Only for the inbox (M13); the social pilot's example file does not set them.
BEDROCK_VARIABLES = [
    "BEDROCK_REGION",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_PROFILE",
]
VARIABLES = [
    "APP_ENV",
    "ALLOWED_HOSTS",
    "MODULES",
    "DATABASE_URL",
    "STORAGE_DIR",
    "SESSION_COOKIE_SECURE",
    "LLM_PROVIDER",
    "LLM_MODEL",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "IMAGE_GENERATION_ENABLED",
    "IMAGE_PROVIDER",
    "BRAND_PROFILES_DIR",
    "BRAND_PROFILE",
    *BEDROCK_VARIABLES,
]


@pytest.fixture
def production_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A complete, valid production configuration with fictitious values outside the repo."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "kunde.yaml").write_text(
        (PROJECT_ROOT / "profiles" / "brand" / "demo.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    values = {
        "APP_ENV": "production",
        "ALLOWED_HOSTS": "social.example.invalid",
        "MODULES": "social",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'prod.db'}",
        "STORAGE_DIR": str(tmp_path / "raw"),
        "LLM_PROVIDER": "anthropic",
        "LLM_MODEL": "modell-test",
        "ANTHROPIC_API_KEY": "sk-ant-test-0000000000",
        "BRAND_PROFILES_DIR": str(profiles),
        "BRAND_PROFILE": "kunde",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return tmp_path


def test_complete_production_configuration_has_no_problems(production_env: Path) -> None:
    assert is_production()
    assert production_problems(["social"]) == []
    require_production_config(["social"])


def test_development_mode_needs_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    assert not is_production()
    assert demo_features_enabled()
    require_production_config(["inbox", "social"])


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"MODULES": None}, "MODULES fehlt"),
        ({"ALLOWED_HOSTS": None}, "ALLOWED_HOSTS fehlt"),
        ({"ALLOWED_HOSTS": "*"}, "kein „*“"),
        ({"DATABASE_URL": None}, "DATABASE_URL fehlt"),
        ({"DATABASE_URL": "sqlite:///./data/posteingang.db"}, "DATABASE_URL zeigt in das"),
        ({"STORAGE_DIR": None}, "STORAGE_DIR fehlt"),
        ({"STORAGE_DIR": "data/raw"}, "STORAGE_DIR zeigt in das"),
        ({"SESSION_COOKIE_SECURE": "0"}, "SESSION_COOKIE_SECURE"),
        ({"LLM_PROVIDER": None}, "LLM_PROVIDER muss"),
        ({"LLM_PROVIDER": "fake"}, "nicht „fake“"),
        ({"LLM_MODEL": None}, "LLM_MODEL fehlt"),
        ({"ANTHROPIC_API_KEY": None}, "ANTHROPIC_API_KEY fehlt"),
        ({"ANTHROPIC_API_KEY": "„hier-eintragen“"}, "unzulässige Zeichen"),
        ({"IMAGE_GENERATION_ENABLED": "true", "IMAGE_PROVIDER": "fake"}, "IMAGE_PROVIDER muss"),
        ({"IMAGE_GENERATION_ENABLED": "true", "IMAGE_PROVIDER": "openai"}, "OPENAI_API_KEY fehlt"),
        ({"BRAND_PROFILES_DIR": None}, "BRAND_PROFILES_DIR fehlt"),
        ({"BRAND_PROFILES_DIR": "profiles/brand"}, "fiktive Demo-Profile"),
        ({"BRAND_PROFILE": None}, "BRAND_PROFILE fehlt"),
        ({"BRAND_PROFILE": "gibt-es-nicht"}, "Markenprofil nicht gefunden"),
    ],
)
def test_missing_or_unsafe_settings_are_named(
    production_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, str | None],
    expected: str,
) -> None:
    for name, value in change.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    problems = production_problems(["social"])

    assert any(expected in problem for problem in problems), problems
    with pytest.raises(ProductionConfigError, match="Produktivkonfiguration unvollständig"):
        require_production_config(["social"])


def test_problems_never_contain_secret_values(
    production_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant geheim mit leerzeichen")
    text = "\n".join(production_problems(["social"]))
    assert "geheim" not in text
    assert "ANTHROPIC_API_KEY" in text


def _use_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valid Bedrock settings with fictitious credentials (ROADMAP M13)."""
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("LLM_MODEL", "eu.anthropic.claude-opus-5-5")
    monkeypatch.setenv("BEDROCK_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "fiktiver-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_brand_profile_is_only_checked_with_the_social_module(
    production_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BRAND_PROFILES_DIR")
    _use_bedrock(monkeypatch)
    assert production_problems(["inbox"]) == []


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_inbox_in_production_requires_bedrock(
    production_env: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000000000")

    problems = production_problems(["inbox", "social"])

    assert any("nur mit LLM_PROVIDER=bedrock" in problem for problem in problems), problems
    with pytest.raises(ProductionConfigError):
        require_production_config(["inbox"])


def test_social_only_pilot_keeps_its_provider(production_env: Path) -> None:
    # The Bedrock rule applies to the inbox only; the social pilot stays as decided (7.1).
    assert production_problems(["social"]) == []


def test_bedrock_configuration_for_inbox_and_social(
    production_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_bedrock(monkeypatch)
    assert production_problems(["inbox", "social"]) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"BEDROCK_REGION": None}, "BEDROCK_REGION fehlt"),
        ({"BEDROCK_REGION": "us-east-1"}, "keine zulässige EU-Region"),
        ({"BEDROCK_REGION": "eu-west-2"}, "keine zulässige EU-Region"),
        ({"LLM_MODEL": None}, "LLM_MODEL fehlt"),
        ({"LLM_MODEL": "anthropic.claude-opus-5-5"}, "EU-Inferenzprofil"),
        ({"LLM_MODEL": "global.anthropic.claude-opus-5-5"}, "EU-Inferenzprofil"),
        ({"AWS_BEARER_TOKEN_BEDROCK": None}, "Zugang zu AWS Bedrock fehlt"),
    ],
)
def test_bedrock_problems_are_named(
    production_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, str | None],
    expected: str,
) -> None:
    _use_bedrock(monkeypatch)
    for name, value in change.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    problems = production_problems(["inbox"])

    assert any(expected in problem for problem in problems), problems


def test_production_example_file_is_complete_and_without_secrets() -> None:
    values = dict(
        line.split("=", 1)
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    assert values["APP_ENV"] == "production"
    assert values["MODULES"] == "social"
    assert values["SESSION_COOKIE_SECURE"] == "1"
    assert values["OPENAI_API_KEY"] == ""
    # Pilot decision: one provider (OpenAI) for text and images.
    assert values["LLM_PROVIDER"] == "openai"
    assert values["IMAGE_PROVIDER"] == "openai"
    assert values["LLM_MODEL"] == ""
    assert "ANTHROPIC_API_KEY" not in values
    for name in VARIABLES:
        if name not in {"IMAGE_GENERATION_ENABLED", "ANTHROPIC_API_KEY", *BEDROCK_VARIABLES}:
            assert name in values, name
    assert ".invalid" in values["ALLOWED_HOSTS"]


# --- the application in production mode ---


@pytest.fixture
def production_app(
    production_env: Path, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., TestClient]:
    monkeypatch.setattr(main_module, "engine", engine)
    user = add_test_user(engine, TEST_USER, Role.ADMIN)

    def _session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    def build(base_url: str = "https://social.example.invalid") -> TestClient:
        application = main_module.create_app()
        application.dependency_overrides[get_session] = _session
        return login_client(TestClient(application, base_url=base_url), engine, user)

    return build


def test_app_starts_in_production_with_only_social(
    production_app: Callable[..., TestClient],
) -> None:
    with production_app() as client:
        html = client.get("/").text
        assert 'href="/social"' in html
        assert 'href="/inbox"' not in html
        assert client.get("/inbox").status_code == 404
        # Production: no demo notice, no demo data.
        assert "data-demo-notice" not in html
        assert "Demo-Kampagne anlegen" not in client.get("/social/campaigns").text
        assert client.post("/social/campaigns/demo").status_code == 404
        settings = client.get("/settings").text
        assert "Produktivbetrieb" in settings


def test_app_refuses_to_start_with_incomplete_production_settings(
    production_app: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    with pytest.raises(ProductionConfigError, match="LLM_PROVIDER"), production_app():
        pass


def test_unknown_host_names_are_refused(production_app: Callable[..., TestClient]) -> None:
    client = production_app(base_url="https://angreifer.example.invalid")
    assert client.get("/", follow_redirects=False).status_code == 400
    # The container health check calls localhost.
    assert production_app(base_url="http://localhost").get("/health").status_code == 200


def test_without_allowed_hosts_every_host_works_in_development(client: TestClient) -> None:
    assert client.get("/").status_code == 200


def test_debug_is_off() -> None:
    assert main_module.create_app().debug is False


def test_development_shows_demo_features(client: TestClient) -> None:
    assert "data-demo-notice" in client.get("/").text
    assert "Demo-Kampagne anlegen" in client.get("/social/campaigns").text
    assert "Beispieldaten laden" in client.get("/inbox").text


def test_inbox_demo_import_is_refused_in_production(
    client: TestClient,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(inbox_cli, "engine", engine)

    assert inbox_cli.main(["import-samples"]) == 1
    assert "Produktivbetrieb" in capsys.readouterr().err
    assert client.post("/samples/import").status_code == 404
    assert "Beispieldaten laden" not in client.get("/inbox").text


# --- CLI ---


def test_config_check_command(
    production_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert top_cli.main(["config-check"]) == 0
    assert "vollständig" in capsys.readouterr().out

    monkeypatch.delenv("ALLOWED_HOSTS")
    assert top_cli.main(["config-check"]) == 1
    assert "ALLOWED_HOSTS fehlt" in capsys.readouterr().err

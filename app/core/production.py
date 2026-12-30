"""Production mode (ROADMAP_pilot P3): stricter settings and a start-up check.

`APP_ENV=production` switches the installation to production mode. Then the application only
starts if every required setting is present and safe; otherwise it stops with a clear list of
problems instead of misbehaving silently (e.g. with the offline fake provider or a database
file inside the container). Secrets are only read from environment variables.
"""

import os
from collections.abc import Sequence
from pathlib import Path

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Receive, Scope, Send

from app.core.config import MODULES_VARIABLE, PROJECT_ROOT
from app.core.llm.bedrock_config import (
    REGION_VARIABLE,
    credentials_problem,
    model_problem,
    region_problem,
)
from app.core.provider_errors import api_key_problem

APP_ENV_VARIABLE = "APP_ENV"
PRODUCTION = "production"
ALLOWED_HOSTS_VARIABLE = "ALLOWED_HOSTS"

BEDROCK = "bedrock"
_LLM_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
_IMAGE_KEYS = {"openai": "OPENAI_API_KEY"}
_OFF = {"0", "false", "no", "off"}
_ON = {"1", "true", "yes", "on"}


class ProductionConfigError(RuntimeError):
    """Production mode with missing or unsafe settings; the message lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        lines = "\n".join(f"  - {problem}" for problem in problems)
        super().__init__(
            f"Produktivkonfiguration unvollständig ({APP_ENV_VARIABLE}=production):\n{lines}"
        )


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def is_production() -> bool:
    return _env(APP_ENV_VARIABLE).lower() == PRODUCTION


def allowed_hosts() -> list[str]:
    """Host names the application answers to (env ALLOWED_HOSTS, comma-separated)."""
    return [
        host.strip().lower() for host in _env(ALLOWED_HOSTS_VARIABLE).split(",") if host.strip()
    ]


def demo_features_enabled() -> bool:
    """Demo data (sample import, demo campaign) and the demo notice: never in production."""
    return not is_production()


def _inside_repository(raw: str) -> bool:
    path = Path(raw)
    path = path if path.is_absolute() else PROJECT_ROOT / path
    return path.resolve().is_relative_to(PROJECT_ROOT.resolve())


def _require(name: str, problems: list[str], hint: str = "") -> str:
    value = _env(name)
    if not value:
        problems.append(f"{name} fehlt{f' ({hint})' if hint else ''}")
    return value


def production_problems(
    enabled_modules: list[str], module_problems: Sequence[str] = ()
) -> list[str]:
    """Missing or unsafe settings for production mode (empty list = ready to start).

    Only names of variables are reported, never their values. `module_problems`: findings of
    the modules themselves (core does not know their settings).
    """
    problems: list[str] = [*module_problems]
    _require(MODULES_VARIABLE, problems, "ausdrücklich setzen, im Pilot: social")

    hosts = allowed_hosts()
    if not hosts:
        problems.append(f"{ALLOWED_HOSTS_VARIABLE} fehlt (Hostname der Installation)")
    elif "*" in hosts:
        problems.append(f"{ALLOWED_HOSTS_VARIABLE} darf kein „*“ enthalten")

    database = _require("DATABASE_URL", problems, "Datenbank im persistenten Speicher")
    if database.startswith("sqlite:///") and _inside_repository(
        database.removeprefix("sqlite:///")
    ):
        problems.append(
            "DATABASE_URL zeigt in das Programmverzeichnis (persistenten Speicher nutzen)"
        )
    storage = _require("STORAGE_DIR", problems, "Ablage für Dateien und Bilder")
    if storage and _inside_repository(storage):
        problems.append(
            "STORAGE_DIR zeigt in das Programmverzeichnis (persistenten Speicher nutzen)"
        )

    if _env("SESSION_COOKIE_SECURE").lower() in _OFF:
        problems.append("SESSION_COOKIE_SECURE darf im Produktivbetrieb nicht ausgeschaltet sein")

    llm = _env("LLM_PROVIDER").lower()
    if llm == BEDROCK:
        _bedrock_problems(problems)
    elif llm not in _LLM_KEYS:
        problems.append(
            "LLM_PROVIDER muss „bedrock“, „anthropic“ oder „openai“ sein (nicht „fake“)"
        )
    else:
        _require("LLM_MODEL", problems, "Modell des KI-Anbieters")
        _key_problem(_LLM_KEYS[llm], problems)
    if "inbox" in enabled_modules and llm != BEDROCK:
        # ENTSCHEIDUNGEN 2: customer e-mails only to Claude via AWS Bedrock in the EU (M13).
        problems.append(
            "Posteingang im Produktivbetrieb nur mit LLM_PROVIDER=bedrock "
            "(Kundendaten nur über AWS Bedrock in der EU)"
        )

    if _env("IMAGE_GENERATION_ENABLED").lower() in _ON:
        image = _env("IMAGE_PROVIDER").lower()
        if image not in _IMAGE_KEYS:
            problems.append("IMAGE_PROVIDER muss „openai“ sein, wenn KI-Bilder eingeschaltet sind")
        else:
            _key_problem(_IMAGE_KEYS[image], problems)

    if "social" in enabled_modules:
        directory = _require(
            "BRAND_PROFILES_DIR", problems, "Ordner mit dem Markenprofil außerhalb des Programms"
        )
        brand = _require("BRAND_PROFILE", problems, "Name des Markenprofils")
        if directory and _inside_repository(directory):
            problems.append(
                "BRAND_PROFILES_DIR zeigt in das Repository (dort liegen nur fiktive Demo-Profile)"
            )
        elif directory and brand and not (Path(directory) / f"{brand}.yaml").is_file():
            problems.append("Markenprofil nicht gefunden: BRAND_PROFILES_DIR/BRAND_PROFILE.yaml")
    return problems


def _bedrock_problems(problems: list[str]) -> None:
    """EU region, EU inference profile and AWS credentials (ROADMAP M13)."""
    for problem in (
        region_problem(_env(REGION_VARIABLE)),
        model_problem(_env("LLM_MODEL")),
        credentials_problem(),
    ):
        if problem:
            problems.append(problem)


def _key_problem(variable: str, problems: list[str]) -> None:
    if not _env(variable):
        problems.append(f"{variable} fehlt (API-Schlüssel des KI-Anbieters)")
        return
    problem = api_key_problem(variable)
    if problem:
        problems.append(problem)


def require_production_config(
    enabled_modules: list[str], module_problems: Sequence[str] = ()
) -> None:
    """Start-up check: raise with all problems in production mode, do nothing otherwise."""
    if not is_production():
        return
    problems = production_problems(enabled_modules, module_problems)
    if problems:
        raise ProductionConfigError(problems)


class HostCheckMiddleware(TrustedHostMiddleware):
    """Answer only to ALLOWED_HOSTS (no Host header spoofing behind the proxy).

    `/health` stays reachable under every host name so that the container health check
    (which calls `localhost`) works without listing internal names.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") == "/health":
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)

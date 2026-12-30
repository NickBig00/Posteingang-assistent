"""FastAPI application entry point: assembles core and the enabled modules."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI

from app.core.auth import enforce_access, register_auth
from app.core.config import app_title, enabled_modules
from app.core.db import engine
from app.core.logging_config import setup_logging
from app.core.migrations import require_current_schema
from app.core.overview import OverviewProvider
from app.core.production import HostCheckMiddleware, allowed_hosts, require_production_config
from app.core.web import (
    OVERVIEW_ENTRY,
    SETTINGS_ENTRY,
    BrandColorProvider,
    NavEntry,
    log_configuration_problems,
    mount_static,
    register_error_handlers,
)
from app.core.web import router as core_router
from app.inbox import web as inbox_web
from app.inbox.overview import inbox_overview
from app.social import web as social_web
from app.social.overview import social_overview
from app.social.profiles import profile_brand_color
from app.social.publications import start_publication_sync
from app.social.publishing.factory import publishing_problems

# Available modules in navigation order: key -> (routes, sidebar entries, start page figures).
MODULES: dict[str, tuple[APIRouter, list[NavEntry], OverviewProvider]] = {
    "inbox": (inbox_web.router, [inbox_web.NAV_ENTRY], inbox_overview),
    "social": (
        social_web.router,
        [social_web.NAV_ENTRY, social_web.CALENDAR_NAV_ENTRY, social_web.METRICS_NAV_ENTRY],
        social_overview,
    ),
}


# Modules whose profile may set the brand colour of the interface.
BRAND_COLOR_PROVIDERS: dict[str, BrandColorProvider] = {"social": profile_brand_color}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    # Production mode: refuse to start with missing or unsafe settings (clear list of problems).
    enabled = enabled_modules(list(MODULES))
    social_problems = publishing_problems(production=True) if "social" in enabled else []
    require_production_config(enabled, social_problems)
    log_configuration_problems()
    # Schema changes only by migration (`db-upgrade`); never patched at start-up.
    require_current_schema(engine)
    # Direct posting: read back what the publishing service did (only if configured).
    sync = start_publication_sync(engine) if "social" in enabled else None
    try:
        yield
    finally:
        if sync is not None:
            sync.stop()


def create_app() -> FastAPI:
    """Build the application with the modules enabled via env `MODULES`."""
    # Every route requires a login (except /login and /health) and a CSRF token for changes.
    # The generated API docs are switched off: they would bypass the login.
    application = FastAPI(
        title=app_title(),
        version="0.1.0",
        lifespan=lifespan,
        debug=False,  # never show tracebacks to users
        dependencies=[Depends(enforce_access)],
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    if allowed_hosts():
        application.add_middleware(HostCheckMiddleware, allowed_hosts=allowed_hosts())
    mount_static(application)
    register_error_handlers(application)
    register_auth(application)
    application.include_router(core_router)
    navigation: list[NavEntry] = [OVERVIEW_ENTRY]
    providers: list[OverviewProvider] = []
    enabled = enabled_modules(list(MODULES))
    for key in enabled:
        router, entries, provider = MODULES[key]
        application.include_router(router)
        navigation.extend(entries)
        providers.append(provider)
    application.state.navigation = [*navigation, SETTINGS_ENTRY]
    application.state.overview_providers = providers
    # Brand colour of the interface from the brand profile (env BRAND_COLOR takes precedence).
    application.state.brand_color_providers = [
        provider for key, provider in BRAND_COLOR_PROVIDERS.items() if key in enabled
    ]
    return application


app = create_app()

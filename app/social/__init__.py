"""Social media module (docs/SPEC_social.md): briefings, AI drafts, checks, approval, calendar."""

# Register the tables with the shared metadata (migrations/env.py imports this package).
from app.social import models as _models  # noqa: F401

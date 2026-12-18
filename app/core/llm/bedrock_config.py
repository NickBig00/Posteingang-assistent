"""Configuration rules for Claude via AWS Bedrock in the EU (ROADMAP M13).

Pure functions without the SDK, shared by the provider and the production start-up check.
Customer data of the inbox may only be processed inside the European Union, so the rules
are deliberately strict:

- The region (env `BEDROCK_REGION`) must be an AWS region located in an EU member state.
  London (`eu-west-2`) and Zurich (`eu-central-2`) carry the prefix `eu-` but are outside the
  EU and are rejected.
- The model (env `LLM_MODEL`) must be an EU inference profile (`eu.` prefix). A plain model
  ID may be routed through the global endpoint, i.e. outside the EU; `global.`, `us.`, `apac.`
  and other prefixes are rejected for the same reason.
- The endpoint is derived from the validated region only; a base URL from the environment
  (`ANTHROPIC_BEDROCK_MANTLE_BASE_URL`) is never used.
"""

import os

from app.core.provider_errors import ProviderConfigError

REGION_VARIABLE = "BEDROCK_REGION"
MODEL_VARIABLE = "LLM_MODEL"

# AWS regions in EU member states (Frankfurt, Ireland, Paris, Stockholm, Milan, Spain).
EU_REGIONS = frozenset(
    {"eu-central-1", "eu-west-1", "eu-west-3", "eu-north-1", "eu-south-1", "eu-south-2"}
)
EU_PROFILE_PREFIX = "eu."
DEFAULT_MODEL = "eu.anthropic.claude-opus-5-5"

# Credentials the SDK reads from the environment: a Bedrock API key (bearer token) or
# AWS access keys, alternatively a named profile from the AWS configuration files.
BEARER_TOKEN_VARIABLE = "AWS_BEARER_TOKEN_BEDROCK"  # noqa: S105 - name of a variable, no secret
ACCESS_KEY_VARIABLES = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
PROFILE_VARIABLE = "AWS_PROFILE"


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def region_problem(region: str) -> str | None:
    """Why `region` is not allowed for customer data (None: an EU region)."""
    if not region:
        return f"{REGION_VARIABLE} fehlt (AWS-Region in der EU, z. B. eu-central-1)"
    if region.lower() not in EU_REGIONS:
        allowed = ", ".join(sorted(EU_REGIONS))
        return f"{REGION_VARIABLE} ist keine zulässige EU-Region (erlaubt: {allowed})"
    return None


def model_problem(model: str) -> str | None:
    """Why `model` could be processed outside the EU (None: an EU inference profile)."""
    if not model:
        return f"{MODEL_VARIABLE} fehlt (EU-Inferenzprofil, z. B. {DEFAULT_MODEL})"
    if not model.lower().startswith(EU_PROFILE_PREFIX):
        return (
            f"{MODEL_VARIABLE} muss für Bedrock ein EU-Inferenzprofil sein (Präfix „eu.“, "
            f"z. B. {DEFAULT_MODEL}); andere Modellkennungen können außerhalb der EU "
            "verarbeitet werden"
        )
    return None


def credentials_problem() -> str | None:
    """Missing AWS credentials (only names of variables, never values)."""
    if _env(BEARER_TOKEN_VARIABLE) or _env(PROFILE_VARIABLE):
        return None
    if all(_env(name) for name in ACCESS_KEY_VARIABLES):
        return None
    return (
        f"Zugang zu AWS Bedrock fehlt ({BEARER_TOKEN_VARIABLE} oder "
        f"{' und '.join(ACCESS_KEY_VARIABLES)} oder {PROFILE_VARIABLE})"
    )


def require_eu_region(region: str) -> str:
    """The normalised region; raises ProviderConfigError outside the EU."""
    problem = region_problem(region.strip())
    if problem:
        raise ProviderConfigError(problem)
    return region.strip().lower()


def require_eu_model(model: str) -> str:
    """The model ID; raises ProviderConfigError unless it is an EU inference profile."""
    problem = model_problem(model.strip())
    if problem:
        raise ProviderConfigError(problem)
    return model.strip()


def mantle_base_url(region: str) -> str:
    """Bedrock endpoint for the Claude Messages API in `region` (validated first)."""
    return f"https://bedrock-mantle.{require_eu_region(region)}.api.aws/anthropic"

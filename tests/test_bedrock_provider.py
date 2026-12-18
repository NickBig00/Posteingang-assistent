"""Claude via AWS Bedrock in the EU (ROADMAP M13). No network: stubbed messages API."""

from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.core.llm.base import LLMProviderError, LLMRefusalError
from app.core.llm.bedrock_config import (
    DEFAULT_MODEL,
    EU_REGIONS,
    credentials_problem,
    mantle_base_url,
    model_problem,
    region_problem,
)
from app.core.llm.bedrock_provider import BedrockProvider
from app.core.llm.factory import get_provider
from app.core.provider_errors import ProviderConfigError

AWS_VARIABLES = [
    "BEDROCK_REGION",
    "LLM_MODEL",
    "LLM_EFFORT",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
]


@pytest.fixture(autouse=True)
def clean_aws_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in AWS_VARIABLES:
        monkeypatch.delenv(name, raising=False)


class _StubMessages:
    def __init__(self, response: object = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.kwargs: dict[str, object] = {}

    def create(self, **kwargs: object) -> object:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def _response(text: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        model=DEFAULT_MODEL,
    )


# --- region and model rules ---


@pytest.mark.parametrize("region", sorted(EU_REGIONS))
def test_eu_regions_are_allowed(region: str) -> None:
    assert region_problem(region) is None


@pytest.mark.parametrize(
    "region",
    ["us-east-1", "us-west-2", "ap-northeast-1", "eu-west-2", "eu-central-2", "global", "eu"],
)
def test_regions_outside_the_eu_are_rejected(region: str) -> None:
    problem = region_problem(region)
    assert problem is not None
    assert "keine zulässige EU-Region" in problem


def test_missing_region_is_reported() -> None:
    assert "BEDROCK_REGION fehlt" in (region_problem("") or "")


@pytest.mark.parametrize(
    "model", ["eu.anthropic.claude-opus-5-5", "eu.anthropic.claude-sonnet-5-5"]
)
def test_eu_inference_profiles_are_allowed(model: str) -> None:
    assert model_problem(model) is None


@pytest.mark.parametrize(
    "model",
    [
        "anthropic.claude-opus-5-5",
        "global.anthropic.claude-opus-5-5",
        "us.anthropic.claude-opus-5-5",
        "apac.anthropic.claude-opus-5-5",
        "claude-opus-5-5",
    ],
)
def test_models_that_may_leave_the_eu_are_rejected(model: str) -> None:
    assert "EU-Inferenzprofil" in (model_problem(model) or "")


def test_endpoint_is_derived_from_the_region_only() -> None:
    assert (
        mantle_base_url("eu-central-1") == "https://bedrock-mantle.eu-central-1.api.aws/anthropic"
    )
    with pytest.raises(ProviderConfigError):
        mantle_base_url("us-east-1")


def test_credentials_accept_api_key_access_keys_or_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert credentials_problem() is not None
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFIKTIV0000000000")
    assert credentials_problem() is not None  # secret key still missing
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fiktiv-geheim")
    assert credentials_problem() is None
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "fiktiver-token")
    assert credentials_problem() is None
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK")
    monkeypatch.setenv("AWS_PROFILE", "kunde")
    assert credentials_problem() is None


def test_credentials_problem_names_variables_but_no_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFIKTIVGEHEIM")
    problem = credentials_problem() or ""
    assert "AWS_SECRET_ACCESS_KEY" in problem
    assert "GEHEIM" not in problem


# --- provider ---


def test_provider_rejects_non_eu_region_before_any_request() -> None:
    with pytest.raises(ProviderConfigError, match="EU-Region"):
        BedrockProvider(region="us-east-1", messages_api=_StubMessages())


def test_provider_requires_a_region() -> None:
    with pytest.raises(ProviderConfigError, match="BEDROCK_REGION fehlt"):
        BedrockProvider(messages_api=_StubMessages())


def test_provider_rejects_model_outside_eu_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "global.anthropic.claude-opus-5-5")
    with pytest.raises(ProviderConfigError, match="EU-Inferenzprofil"):
        BedrockProvider(region="eu-central-1", messages_api=_StubMessages())


def test_provider_sends_request_and_audits_region(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEDROCK_REGION", "eu-central-1")
    stub = _StubMessages(_response('{"document_type": "sonstiges", "confidence": 0.9}'))
    provider = BedrockProvider(messages_api=stub)

    completion = provider.complete(task="classify", system="SYS", user="USER")

    assert provider.name == "bedrock"
    assert completion.text == '{"document_type": "sonstiges", "confidence": 0.9}'
    assert completion.model == DEFAULT_MODEL
    assert completion.params["provider"] == "bedrock"
    assert completion.params["region"] == "eu-central-1"
    assert completion.params["fallback_enabled"] is False
    assert stub.kwargs["model"] == DEFAULT_MODEL
    assert stub.kwargs["system"] == "SYS"
    # Server-side fallbacks do not exist on Bedrock: no beta, no fallbacks parameter.
    assert "fallbacks" not in stub.kwargs
    assert "betas" not in stub.kwargs


def test_provider_ignores_fallback_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_FALLBACK", "true")
    provider = BedrockProvider(region="eu-west-1", messages_api=_StubMessages())
    assert provider.fallback is False


def test_provider_refusal_is_reported() -> None:
    provider = BedrockProvider(
        region="eu-central-1", messages_api=_StubMessages(_response("", "refusal"))
    )
    with pytest.raises(LLMRefusalError):
        provider.complete(task="extract", system="s", user="u")


def test_connection_errors_are_wrapped() -> None:
    request = httpx2.Request("POST", "https://bedrock-mantle.eu-central-1.api.aws/anthropic")
    provider = BedrockProvider(
        region="eu-central-1",
        messages_api=_StubMessages(error=anthropic.APIConnectionError(request=request)),
    )
    with pytest.raises(LLMProviderError, match="AWS Bedrock API not reachable"):
        provider.complete(task="draft", system="s", user="u")


def test_status_errors_name_the_service() -> None:
    request = httpx2.Request("POST", "https://bedrock-mantle.eu-central-1.api.aws/anthropic")
    response = httpx2.Response(403, request=request, json={"message": "access denied"})
    error = anthropic.PermissionDeniedError("access denied", response=response, body=None)
    provider = BedrockProvider(region="eu-central-1", messages_api=_StubMessages(error=error))

    with pytest.raises(LLMProviderError, match=r"AWS Bedrock API error \(HTTP 403\)"):
        provider.complete(task="draft", system="s", user="u")


def test_factory_builds_client_for_eu_endpoint_and_ignores_base_url_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("BEDROCK_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "fiktiver-token-ohne-wert")
    monkeypatch.setenv(
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL", "https://bedrock-mantle.us-east-1.api.aws"
    )

    provider = get_provider()

    assert isinstance(provider, BedrockProvider)
    assert provider.model == DEFAULT_MODEL
    client = provider._messages._client  # type: ignore[attr-defined]  # SDK resource internals
    assert str(client.base_url).startswith("https://bedrock-mantle.eu-central-1.api.aws/anthropic")


def test_factory_with_non_eu_region_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")
    with pytest.raises(ProviderConfigError):
        get_provider("bedrock")

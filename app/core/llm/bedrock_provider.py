"""LLM provider: Claude via AWS Bedrock in an EU region (ROADMAP M13).

Intended for the inbox with real customer data. Same request, parsing and error handling as
the Anthropic provider; only the transport differs. Region and model are checked against the
EU rules in `bedrock_config` before any client exists, so a misconfiguration fails before
the first request. Credentials are read by the SDK from the environment (Bedrock API key or
AWS access keys); they never appear in code or configuration files.

Server-side fallbacks are not available on Bedrock, so a refusal is reported as such
(the pipeline then marks the item for manual review).
"""

import os

from anthropic import AnthropicBedrockMantle
from pydantic import JsonValue

from app.core.llm.anthropic_provider import AnthropicProvider, _MessagesAPI
from app.core.llm.bedrock_config import (
    BEARER_TOKEN_VARIABLE,
    DEFAULT_MODEL,
    MODEL_VARIABLE,
    REGION_VARIABLE,
    mantle_base_url,
    require_eu_model,
    require_eu_region,
)


class BedrockProvider(AnthropicProvider):
    name = "bedrock"
    service = "AWS Bedrock"
    key_variable = BEARER_TOKEN_VARIABLE

    def __init__(
        self,
        model: str | None = None,
        region: str | None = None,
        effort: str | None = None,
        messages_api: _MessagesAPI | None = None,
    ) -> None:
        self.region = require_eu_region(region or os.environ.get(REGION_VARIABLE) or "")
        model = require_eu_model(model or os.environ.get(MODEL_VARIABLE) or DEFAULT_MODEL)
        if messages_api is None:
            # Explicit base URL: an endpoint from the environment must not bypass the EU check.
            client = AnthropicBedrockMantle(
                aws_region=self.region, base_url=mantle_base_url(self.region)
            )
            messages_api = client.beta.messages
        super().__init__(model=model, effort=effort, messages_api=messages_api, fallback=False)

    def _audit_params(self) -> dict[str, JsonValue]:
        return {"region": self.region}

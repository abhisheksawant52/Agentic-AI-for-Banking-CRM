"""Adapters for the Anthropic Messages API: direct (`anthropic`) and Amazon Bedrock (`bedrock`).

Optional dependency: `pip install anthropic` (direct) or `pip install "anthropic[bedrock]"` (adds boto3).
Structured output is requested with `output_config.format` (JSON schema), so the reply is parseable JSON;
callers still validate shape because a schema guarantees syntax, not business correctness.

Every failure - API status, network, credential resolution, truncation, refusal, bad JSON - is raised as
`LLMError`, which is what lets planner and writer fall back instead of failing the conversation.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

from .base import LLMError, LLMRefusal


class AnthropicLLM:
    name = "anthropic"
    available = True
    reason = ""

    def __init__(self, model: str, *, client: Any = None, api_key: str | None = None, base_url: str = "",
                 timeout_s: float = 60.0, max_retries: int = 2, **provider: Any):
        try:
            import anthropic
        except ImportError as e:
            raise LLMError("The 'anthropic' package is not installed (pip install anthropic).") from e
        if not model:
            raise LLMError("No model id configured: set CRM_LLM_MODEL or [llm].model in the config file.")
        self._sdk = anthropic
        self.model = model
        self.client = client or self._build_client(anthropic, api_key=api_key, base_url=base_url,
                                                   timeout_s=timeout_s, max_retries=max_retries, **provider)
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self._lock = threading.Lock()

    def _build_client(self, sdk: Any, *, api_key: str | None, base_url: str, timeout_s: float, max_retries: int,
                      **_: Any) -> Any:
        kw: dict[str, Any] = {"timeout": timeout_s, "max_retries": max_retries}
        if api_key:
            kw["api_key"] = api_key                 # otherwise the SDK resolves credentials itself (env / local profile)
        if base_url:
            kw["base_url"] = base_url
        try:
            return sdk.Anthropic(**kw)
        except Exception as e:                      # e.g. no credentials anywhere
            raise LLMError(f"Could not create the API client: {e}") from e

    def complete_json(self, *, system: str, user: str, schema: dict[str, Any],
                      effort: str = "low", max_tokens: int = 8000) -> dict[str, Any]:
        sdk = self._sdk
        try:
            resp = self.client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            )
        except sdk.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message}") from e
        except sdk.APIConnectionError as e:
            raise LLMError(f"Network error: {e}") from e
        except sdk.APIError as e:                                   # pragma: no cover
            raise LLMError(f"API error: {e}") from e
        except ModuleNotFoundError as e:
            raise LLMError(f"missing package '{e.name}': install the matching extra, e.g. pip install \"anthropic[bedrock]\"") from e
        except Exception as e:                                      # e.g. botocore credential/signing errors
            raise LLMError(f"{type(e).__name__}: {e}") from e

        with self._lock:
            self.usage["calls"] += 1
            self.usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0) or 0
            self.usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0) or 0

        if resp.stop_reason == "refusal":
            raise LLMRefusal("The model declined this request.")
        if resp.stop_reason == "max_tokens":
            raise LLMError("Completion was truncated (max_tokens).")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if not text:
            raise LLMError("Empty completion.")
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"Completion was not valid JSON: {e}") from e


class BedrockLLM(AnthropicLLM):
    """Amazon Bedrock (Messages-API endpoint). Credentials come from the standard AWS chain: an EC2 instance
    profile, an ECS task role, SSO or a named profile; no API key is stored anywhere. Model ids carry the
    provider prefix Bedrock uses (e.g. `anthropic.<model>`) and are supplied by configuration."""
    name = "bedrock"

    def __init__(self, model: str, *, region: str = "", profile: str = "", **kw: Any):
        region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
        if not region and kw.get("client") is None:
            raise LLMError("No AWS region configured: set [llm.bedrock].region, CRM_AWS_REGION or AWS_REGION.")
        super().__init__(model, region=region, profile=profile, **kw)

    def _build_client(self, sdk: Any, *, timeout_s: float, max_retries: int, region: str = "", profile: str = "",
                      **_: Any) -> Any:
        kw: dict[str, Any] = {"aws_region": region, "timeout": timeout_s, "max_retries": max_retries}
        if profile:
            kw["aws_profile"] = profile
        try:
            return sdk.AnthropicBedrockMantle(**kw)
        except Exception as e:
            raise LLMError(f"Could not create the Bedrock client: {e}. "
                           'Install the AWS extra: pip install "anthropic[bedrock]".') from e

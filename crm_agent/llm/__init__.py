from __future__ import annotations

import os

from ..config import Settings
from .base import LLMClient, LLMError, LLMRefusal, LLMUnavailable, NullLLM

__all__ = ["LLMClient", "LLMError", "LLMRefusal", "LLMUnavailable", "NullLLM", "make_llm"]


def make_llm(settings: Settings) -> LLMClient:
    """Pick and build the LLM backend from `settings` (config file / env / flags already merged).

    offline   -> never call out
    anthropic -> direct Messages API; required, raises if it cannot be built
    bedrock   -> Amazon Bedrock with the AWS credential chain; required, raises if it cannot be built
    auto      -> direct API only when credentials AND a model id are present, otherwise offline
    """
    mode = settings.llm_mode
    if mode == "offline":
        return NullLLM("offline mode selected")
    if mode not in ("auto", "anthropic", "bedrock"):
        raise LLMError(f"unknown LLM provider '{mode}' (use auto, anthropic, bedrock or offline)")
    opts = settings.llm
    key = settings.resolve_api_key()
    if mode == "auto":
        creds = bool(key or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        if not (creds and settings.model):
            why = "no API credentials found" if not creds else "no model configured (CRM_LLM_MODEL / [llm].model)"
            return NullLLM(f"auto mode: {why}")
    try:
        if mode == "bedrock":
            from .anthropic_client import BedrockLLM
            return BedrockLLM(settings.model, region=opts.aws_region, profile=opts.aws_profile,
                              timeout_s=opts.timeout_s, max_retries=opts.max_retries)
        from .anthropic_client import AnthropicLLM
        return AnthropicLLM(settings.model, api_key=key, base_url=opts.base_url,
                            timeout_s=opts.timeout_s, max_retries=opts.max_retries)
    except LLMError as e:
        if mode == "auto":
            return NullLLM(f"auto mode: {e}")
        raise

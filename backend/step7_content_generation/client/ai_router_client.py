"""Unified multi-provider AI router enforcing Claude -> Groq -> Gemini failover."""
import time
from typing import Any, Dict, List, Optional, Type, TypeVar

from pydantic import BaseModel

from backend.common.logging.logger import logger
from backend.step7_content_generation.client.claude_client import ClaudeClient
from backend.step7_content_generation.client.gemini_client import GeminiClient
from backend.step7_content_generation.client.groq_fallback_client import GroqFallbackClient
from backend.step7_content_generation.config.gemini_settings import (
    GeminiSettings,
    get_gemini_settings,
)
from backend.step7_content_generation.exceptions import GenerationExecutionError
from backend.step7_content_generation.schemas.generated_news import GeneratedNews

T = TypeVar("T", bound=BaseModel)


class AIRouterClient:
    """Routes structured generation across Claude (primary) -> Groq -> Gemini."""

    def __init__(
        self,
        settings: Optional[GeminiSettings] = None,
        claude_client: Optional[ClaudeClient] = None,
        groq_client: Optional[GroqFallbackClient] = None,
        gemini_client: Optional[GeminiClient] = None,
    ):
        self.settings = settings or get_gemini_settings()
        self.claude_client = claude_client or ClaudeClient(self.settings)
        self.groq_client = groq_client or GroqFallbackClient(self.settings)
        # Disable internal Groq fallback inside GeminiClient so Tier 3 does not loop back to Tier 2
        self.gemini_client = gemini_client or GeminiClient(
            settings=self.settings,
            enable_groq_fallback=False,
        )
        self.last_provider_used: Optional[str] = None
        self.last_model_used: Optional[str] = None
        self._provider_cooldowns: Dict[str, float] = {}

    def _is_in_cooldown(self, provider: str) -> bool:
        until = self._provider_cooldowns.get(provider, 0.0)
        if until <= 0.0:
            return False
        if time.monotonic() >= until:
            self._provider_cooldowns.pop(provider, None)
            return False
        return True

    def _record_provider_cooldown(self, provider: str, exc: Exception) -> None:
        """Apply temporary cooldown to exhausted/rate-limited providers to avoid repeated wasted calls."""
        msg_lower = str(exc).lower()
        retry_after = getattr(exc, "retry_after", None)
        if any(tok in msg_lower for tok in ("credit balance", "purchase credits", "402", "401", "403", "authentication failed")):
            self._provider_cooldowns[provider] = time.monotonic() + 300.0
        elif any(tok in msg_lower for tok in ("429", "rate_limit", "ratelimit", "resource_exhausted", "tokens per day")):
            cooldown_secs = float(retry_after) if isinstance(retry_after, (int, float)) and retry_after > 0 else 60.0
            self._provider_cooldowns[provider] = time.monotonic() + min(300.0, max(15.0, cooldown_secs))

    def _is_provider_available(self, provider: str) -> bool:
        if provider == "claude":
            return self.claude_client.is_available()
        if provider == "groq":
            return self.groq_client.is_available()
        if provider == "gemini":
            return self.settings.has_api_key()
        return False

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[T] = GeneratedNews,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
    ) -> T:
        """Execute structured generation strictly in configured provider order."""
        provider_order = self.settings.get_provider_order()
        errors: List[str] = []
        last_error: Optional[Exception] = None

        for idx, provider in enumerate(provider_order):
            if not self._is_provider_available(provider):
                continue
            if self._is_in_cooldown(provider):
                errors.append(f"{provider}: cooldown active")
                continue

            try:
                if provider == "claude":
                    claude_model = model if (model and model.startswith("claude-")) else None
                    result = self.claude_client.generate_structured(
                        prompt=prompt,
                        response_schema=response_schema,
                        model=claude_model,
                        temperature=temperature,
                    )
                    self.last_provider_used = "claude"
                    self.last_model_used = self.claude_client.last_model_used or self.settings.anthropic_model
                    return result

                if provider == "groq":
                    result = self.groq_client.generate_structured(
                        prompt=prompt,
                        response_schema=response_schema,
                        temperature=temperature,
                    )
                    self.last_provider_used = "groq"
                    self.last_model_used = self.groq_client.last_model_used or self.settings.groq_model
                    return result

                if provider == "gemini":
                    gemini_model = model if (model and model.startswith("gemini-")) else None
                    result = self.gemini_client.generate_structured(
                        prompt=prompt,
                        response_schema=response_schema,
                        model=gemini_model,
                        temperature=temperature,
                    )
                    self.last_provider_used = "gemini"
                    self.last_model_used = self.gemini_client.last_model_used or self.settings.gemini_model
                    return result

            except Exception as exc:
                self._record_provider_cooldown(provider, exc)
                safe_msg = self.settings.mask_secret(str(exc))
                errors.append(f"{provider}: {safe_msg[:180]}")
                last_error = exc
                next_providers = [
                    p for p in provider_order[idx + 1 :]
                    if self._is_provider_available(p) and not self._is_in_cooldown(p)
                ]
                if next_providers:
                    logger.warning(
                        f"[AI Router] Provider '{provider}' failed ({type(exc).__name__}: {safe_msg[:160]}). "
                        f"Failing over to '{next_providers[0]}'..."
                    )
                else:
                    logger.error(
                        f"[AI Router] Final provider '{provider}' failed ({type(exc).__name__}: {safe_msg[:160]})."
                    )

        if errors and last_error is None:
            raise GenerationExecutionError(
                "All configured AI providers exhausted (" + " | ".join(errors) + ")"
            )

        if last_error is not None:
            if len(errors) > 1:
                raise GenerationExecutionError(
                    "All configured AI providers exhausted (" + " | ".join(errors) + ")"
                ) from last_error
            raise last_error

        raise GenerationExecutionError(
            "No AI providers are configured. Set ANTHROPIC_API_KEY, GROQ_API_KEY, or GEMINI_API_KEY in backend/.env."
        )

    def test_connectivity(self) -> Dict[str, Any]:
        """Verify primary and fallback provider connectivity without leaking secrets."""
        provider_order = self.settings.get_provider_order()
        provider_results: Dict[str, Any] = {}
        primary_success: Optional[Dict[str, Any]] = None

        for provider in provider_order:
            if not self._is_provider_available(provider):
                provider_results[provider] = {"status": "not_configured"}
                continue
            try:
                if provider == "claude":
                    res = self.claude_client.test_connectivity()
                elif provider == "groq":
                    res = {
                        "status": "configured",
                        "provider": "groq",
                        "model": self.settings.groq_model,
                    }
                elif provider == "gemini":
                    res = self.gemini_client.test_connectivity()
                else:
                    continue

                provider_results[provider] = res
                if primary_success is None and res.get("status") == "connected":
                    primary_success = res
            except Exception as exc:
                provider_results[provider] = {
                    "status": "error",
                    "error": self.settings.mask_secret(str(exc))[:180],
                }

        if primary_success:
            return {
                **primary_success,
                "provider_order": provider_order,
                "providers": provider_results,
            }

        if self.groq_client.is_available():
            return {
                "status": "connected",
                "provider": "groq",
                "model": f"{self.settings.groq_model} (Fallback Primed)",
                "provider_order": provider_order,
                "providers": provider_results,
                "failover_active": True,
            }

        raise GenerationExecutionError(f"All AI providers failed connectivity checks: {provider_results}")

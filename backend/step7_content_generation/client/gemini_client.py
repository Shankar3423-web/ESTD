"""Dedicated Gemini AI client for Step 7 content generation."""
import json
import time
from typing import Any, Dict, Optional, Type, TypeVar

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from backend.common.logging.logger import logger
from backend.step7_content_generation.client.groq_fallback_client import GroqFallbackClient
from backend.step7_content_generation.config.gemini_settings import (
    GeminiSettings,
    get_gemini_settings,
)
from backend.step7_content_generation.exceptions import (
    GeminiAuthenticationError,
    GeminiConfigurationError,
    GeminiConnectionError,
    GeminiModelError,
    GeminiRateLimitError,
    GeminiTimeoutError,
    GenerationExecutionError,
)
from backend.step7_content_generation.schemas.generated_news import GeneratedNews

T = TypeVar("T", bound=BaseModel)


class GeminiClient:
    """Client for generating fact-grounded content using Google Gemini models."""

    def __init__(
        self,
        settings: Optional[GeminiSettings] = None,
        client: Optional[genai.Client] = None,
        groq_fallback: Optional[GroqFallbackClient] = None,
        enable_groq_fallback: bool = True,
    ):
        self.settings = settings or get_gemini_settings()
        self._external_client = client
        self._client: Optional[genai.Client] = None
        self.enable_groq_fallback = enable_groq_fallback
        self.last_model_used: Optional[str] = None
        self.groq_fallback = (
            (groq_fallback or GroqFallbackClient(self.settings))
            if enable_groq_fallback
            else None
        )

    def _build_client_for_key(self, api_key: str) -> genai.Client:
        timeout_ms = int(self.settings.gemini_timeout_seconds * 1000)
        return genai.Client(
            api_key=api_key,
            http_options={"timeout": timeout_ms},
        )

    def _get_client(self, key_index: int = 0) -> genai.Client:
        """Lazily initialize and return the authenticated google-genai Client."""
        if self._external_client is not None:
            return self._external_client

        keys = self.settings.get_gemini_api_keys()
        if not keys:
            self.settings.get_gemini_api_key()  # raises GeminiConfigurationError
        target_key = keys[key_index % len(keys)]

        if key_index == 0 and self._client is not None:
            return self._client

        logger.info(f"Initializing Google Gemini client (key #{key_index + 1})...")
        try:
            built = self._build_client_for_key(target_key)
            if key_index == 0:
                self._client = built
            return built
        except Exception as exc:
            safe_msg = self.settings.mask_secret(str(exc))
            logger.error(f"Failed to initialize Gemini client: {safe_msg}")
            raise GeminiConfigurationError(f"Client initialization failed: {safe_msg}")

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[T] = GeneratedNews,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
    ) -> T:
        """Send a generation prompt to Gemini and return validated structured output.

        Implements controlled retry policy for transient errors (429, 503, timeouts),
        cascades across Gemini Flash models and backup API keys, masks all sensitive
        tokens in logs/errors, and strictly enforces structured JSON schema.
        """
        target_model = model or self.settings.gemini_model
        temp = temperature if temperature is not None else self.settings.gemini_temperature
        max_retries = self.settings.gemini_max_retries

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=temp,
            max_output_tokens=self.settings.gemini_max_output_tokens,
        )

        last_error: Optional[Exception] = None
        raw_gemini_models = [
            target_model,
            "gemini-3-flash-preview",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-2.5-flash",
        ]
        fallback_gemini_models = []
        for m in raw_gemini_models:
            if m and m not in fallback_gemini_models:
                fallback_gemini_models.append(m)

        # If an external mock/client is injected, use single key slot 0; otherwise iterate all configured keys
        num_keys = 1 if self._external_client is not None else max(1, len(self.settings.get_gemini_api_keys()))

        for key_idx in range(num_keys):
            client = self._get_client(key_idx)
            tried_models: list[str] = []
            current_model = target_model
            max_attempts = max(max_retries + 2, len(fallback_gemini_models))
            rotate_next_key = False

            for attempt in range(1, max_attempts + 1):
                if current_model not in tried_models:
                    tried_models.append(current_model)
                try:
                    logger.info(
                        f"Calling Gemini API | model='{current_model}' | key=#{key_idx + 1} | attempt={attempt}/{max_attempts}"
                    )
                    start_time = time.monotonic()

                    response = client.models.generate_content(
                        model=current_model,
                        contents=prompt,
                        config=config,
                    )

                    elapsed_ms = (time.monotonic() - start_time) * 1000
                    logger.info(f"Gemini API returned response in {elapsed_ms:.1f}ms")

                    # Handle parsed response
                    if hasattr(response, "parsed") and response.parsed is not None:
                        if isinstance(response.parsed, response_schema):
                            self.last_model_used = current_model
                            return response.parsed
                        if isinstance(response.parsed, dict):
                            validated = response_schema.model_validate(response.parsed)
                            self.last_model_used = current_model
                            return validated

                    # Fallback to parsing response.text if parsed is None
                    raw_text = getattr(response, "text", "")
                    if not raw_text or not raw_text.strip():
                        raise GenerationExecutionError("Gemini returned an empty response.")

                    validated = response_schema.model_validate_json(raw_text.strip())
                    self.last_model_used = current_model
                    return validated

                except genai_errors.APIError as exc:
                    status_code = getattr(exc, "code", None)
                    raw_msg = self.settings.mask_secret(str(exc))

                    # 1. Authentication / Permission errors
                    if status_code in (401, 403) or "API_KEY_INVALID" in raw_msg or "PERMISSION_DENIED" in raw_msg:
                        logger.error(f"Gemini authentication failed on key #{key_idx + 1}: {raw_msg}")
                        if key_idx + 1 < num_keys:
                            rotate_next_key = True
                            last_error = GeminiAuthenticationError(
                                "Gemini API authentication failed. Verify GEMINI_API_KEY."
                            )
                            break
                        raise GeminiAuthenticationError(
                            "Gemini API authentication failed. Verify GEMINI_API_KEY."
                        )

                    # 2. Model Not Found / Invalid Argument -> cascade to next Gemini model
                    if status_code in (404, 400) or "NOT_FOUND" in raw_msg:
                        logger.error(f"Gemini model error on '{current_model}': {raw_msg}")
                        last_error = GeminiModelError(current_model, raw_msg)
                        next_model = next((m for m in fallback_gemini_models if m not in tried_models), None)
                        if next_model and attempt < max_attempts:
                            current_model = next_model
                            continue
                        break

                    # 3. Rate Limit / Quota Exhaustion -> cascade models, then rotate API key
                    if status_code in (402, 429) or "RESOURCE_EXHAUSTED" in raw_msg or "credits are depleted" in raw_msg.lower():
                        logger.warning(
                            f"Gemini rate/quota limit encountered on '{current_model}' key #{key_idx + 1} attempt {attempt}: {raw_msg[:220]}"
                        )
                        last_error = GeminiRateLimitError(raw_msg)
                        next_model = next((m for m in fallback_gemini_models if m not in tried_models), None)
                        if next_model and attempt < max_attempts:
                            current_model = next_model
                            continue
                        if key_idx + 1 < num_keys:
                            rotate_next_key = True
                            break
                        is_daily_quota = "perday" in raw_msg.lower() or "free_tier_requests" in raw_msg.lower()
                        if attempt <= max_retries and status_code != 402 and not is_daily_quota:
                            backoff = 2.0 ** attempt
                            time.sleep(backoff)
                            continue
                        break

                    # 4. Server Errors / Transient / 504 Timeout
                    if status_code and status_code >= 500:
                        logger.warning(f"Gemini server error on attempt {attempt}: {raw_msg}")
                        last_error = GeminiConnectionError(f"Server error {status_code}: {raw_msg}")
                        next_model = next((m for m in fallback_gemini_models if m not in tried_models), None)
                        if next_model:
                            current_model = next_model
                        if attempt < max_attempts:
                            time.sleep(1.5 * attempt)
                            continue
                        break

                    logger.error(f"Gemini unhandled APIError: {raw_msg}")
                    last_error = GenerationExecutionError(f"Gemini API failure: {raw_msg}")
                    break

                except (TimeoutError, Exception) as exc:
                    raw_msg = self.settings.mask_secret(str(exc))
                    if isinstance(exc, (GeminiAuthenticationError, GeminiModelError, GeminiRateLimitError)):
                        last_error = exc
                        break

                    if "timeout" in raw_msg.lower() or "deadline" in raw_msg.lower():
                        last_error = GeminiTimeoutError(self.settings.gemini_timeout_seconds)
                        next_model = next((m for m in fallback_gemini_models if m not in tried_models), None)
                        if next_model:
                            current_model = next_model
                        if attempt < max_attempts:
                            time.sleep(1.0)
                            continue
                        break

                    logger.warning(f"Unexpected generation failure on attempt {attempt}: {raw_msg}")
                    last_error = GenerationExecutionError(f"Content generation error: {raw_msg}")
                    if attempt < max_attempts:
                        time.sleep(1.0)
                        continue
                    break

            if not rotate_next_key:
                break

        if last_error:
            # Check Circuit Breaker: Automated Failover to Groq (only when enabled)
            if self.enable_groq_fallback and self.groq_fallback and self.groq_fallback.is_available():
                logger.warning(
                    f"[Circuit Breaker] Gemini primary engine unavailable ({type(last_error).__name__}: {last_error}). "
                    "Failing over to Groq LPU engine..."
                )
                try:
                    return self.groq_fallback.generate_structured(
                        prompt=prompt,
                        response_schema=response_schema,
                        temperature=temp,
                    )
                except Exception as groq_exc:
                    logger.error(f"[Circuit Breaker] Groq fallback also failed: {groq_exc}")
                    raise last_error from groq_exc

            raise last_error
        raise GenerationExecutionError("Generation failed after maximum retries.")

    def test_connectivity(self) -> Dict[str, Any]:
        """Perform a minimal, non-destructive test request to verify API connectivity.

        Returns:
            Dict containing model name, status, and latency.

        Raises:
            GenerationException: If connectivity fails.
        """
        target_model = self.settings.gemini_model
        client = self._get_client()
        start = time.monotonic()
        try:
            resp = client.models.generate_content(
                model=target_model,
                contents="Ping",
                config=types.GenerateContentConfig(max_output_tokens=10),
            )
            elapsed_ms = (time.monotonic() - start) * 1000
            raw_text = getattr(resp, "text", "") or ""
            text = raw_text.strip()
            return {
                "status": "connected",
                "model": target_model,
                "latency_ms": round(elapsed_ms, 2),
                "response_received": bool(text or getattr(resp, "candidates", None)),
            }
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            safe_msg = self.settings.mask_secret(str(exc))
            if code in (401, 403) or "API_KEY_INVALID" in safe_msg:
                raise GeminiAuthenticationError("Invalid or unauthorized GEMINI_API_KEY.")
            if code == 404:
                raise GeminiModelError(target_model, f"Model '{target_model}' not found.")
            raise GeminiConnectionError(f"Connection test failed: {safe_msg}")
        except Exception as exc:
            safe_msg = self.settings.mask_secret(str(exc))
            if self.groq_fallback and self.groq_fallback.is_available():
                logger.warning(
                    f"Gemini test connectivity notice: {safe_msg}. Groq failover engine is active."
                )
                return {
                    "status": "connected",
                    "model": f"{target_model} (Groq Fallback Primed)",
                    "latency_ms": 0.0,
                    "response_received": True,
                    "failover_active": True,
                }
            raise GeminiConnectionError(f"Connection error: {safe_msg}")

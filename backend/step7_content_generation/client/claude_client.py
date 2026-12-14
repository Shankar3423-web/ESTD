"""Anthropic Claude AI client for Step 7 content generation and ESTD intelligence."""
import json
import re
import time
from typing import Any, Dict, List, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel

from backend.common.logging.logger import logger
from backend.step7_content_generation.config.gemini_settings import (
    GeminiSettings,
    get_gemini_settings,
)
from backend.step7_content_generation.exceptions import (
    ClaudeAuthenticationError,
    ClaudeBillingError,
    ClaudeConnectionError,
    ClaudeModelError,
    ClaudeRateLimitError,
    ClaudeTimeoutError,
    GenerationExecutionError,
)
from backend.step7_content_generation.schemas.generated_news import GeneratedNews

T = TypeVar("T", bound=BaseModel)

ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_API_VERSION = "2023-06-01"
STRUCTURED_TOOL_NAME = "emit_structured_output"


def _sanitize_json_schema_for_anthropic(node: Any) -> Any:
    """Convert a Pydantic JSON schema into Anthropic strict output_config json_schema format."""
    if isinstance(node, dict):
        out: Dict[str, Any] = {}
        for k, v in node.items():
            if k in ("minLength", "maxLength", "minimum", "maximum", "format", "default"):
                continue
            # Strip JSON Schema metadata "title": "..." without removing actual object properties named "title"
            if k == "title" and isinstance(v, str):
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {prop_name: _sanitize_json_schema_for_anthropic(prop_schema) for prop_name, prop_schema in v.items()}
                continue
            out[k] = _sanitize_json_schema_for_anthropic(v)
        if out.get("type") == "object" or "properties" in out:
            out["additionalProperties"] = False
            if "properties" in out and isinstance(out["properties"], dict):
                out["required"] = list(out["properties"].keys())
        return out
    if isinstance(node, list):
        return [_sanitize_json_schema_for_anthropic(item) for item in node]
    return node


class ClaudeClient:
    """Primary AI client using Anthropic Claude Messages API with workspace scoping and model fallback."""

    def __init__(
        self,
        settings: Optional[GeminiSettings] = None,
        timeout: Optional[float] = None,
    ):
        self.settings = settings or get_gemini_settings()
        self.timeout = timeout if timeout is not None else self.settings.anthropic_timeout_seconds
        self.last_model_used: Optional[str] = None

    def is_available(self) -> bool:
        """Return True if at least one Anthropic API key is configured."""
        return self.settings.has_anthropic_api_key()

    def _build_headers(self, api_key: str) -> Dict[str, str]:
        headers = {
            "x-api-key": api_key,
            "anthropic-version": ANTHROPIC_API_VERSION,
            "content-type": "application/json",
        }
        workspace_id = (self.settings.anthropic_workspace_id or "").strip()
        if workspace_id:
            headers["anthropic-workspace-id"] = workspace_id
        return headers

    @staticmethod
    def _supports_temperature(model_name: str) -> bool:
        """Claude 5.x models deprecate the temperature parameter; omit it for 5.x models."""
        return not bool(re.search(r"-5(?:[.-]|$)", model_name))

    @staticmethod
    def _sanitize_unescaped_control_chars(raw: str) -> str:
        """Escape literal control newlines/tabs inside JSON string literals."""
        out: List[str] = []
        in_string = False
        escaped = False
        for ch in raw:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == "\\" and in_string:
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                in_string = not in_string
                out.append(ch)
                continue
            if in_string:
                if ch == "\n":
                    out.append("\\n")
                    continue
                if ch == "\r":
                    out.append("\\r")
                    continue
                if ch == "\t":
                    out.append("\\t")
                    continue
            out.append(ch)
        return "".join(out)

    @classmethod
    def _parse_json_with_repair(cls, cleaned: str) -> Dict[str, Any]:
        """Parse JSON with a safe control-character and outer-brace recovery pass."""
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as first_exc:
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            candidate = cleaned[start : end + 1] if (start != -1 and end > start) else cleaned
            sanitized = cls._sanitize_unescaped_control_chars(candidate)
            try:
                return json.loads(sanitized)
            except json.JSONDecodeError:
                raise first_exc

    @classmethod
    def _extract_structured_payload(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        """Extract structured dict from Anthropic text JSON block or tool_use block."""
        content_blocks = data.get("content") or []
        for block in content_blocks:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tool_input = block.get("input")
                if isinstance(tool_input, dict):
                    return tool_input

        text_parts = [
            block.get("text", "")
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        raw_text = "\n".join(text_parts).strip()
        if not raw_text:
            raise GenerationExecutionError("Claude returned an empty response.")

        cleaned = re.sub(r"^```(?:json)?\s*", "", raw_text, flags=re.MULTILINE)
        cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()
        try:
            return cls._parse_json_with_repair(cleaned)
        except json.JSONDecodeError as exc:
            if data.get("stop_reason") == "max_tokens":
                raise GenerationExecutionError(
                    f"Claude output truncated at max_tokens limit ({exc})."
                ) from exc
            raise

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[T] = GeneratedNews,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
    ) -> T:
        """Generate structured output matching response_schema via Anthropic Claude.

        Uses Anthropic strict JSON schema output_config (compatible with Claude 5.5 models),
        cascades through configured Claude models (claude-haiku-5-5 -> claude-sonnet-5-5),
        and fails fast on billing/auth exhaustion so the router switches immediately to Groq/Gemini.
        """
        api_keys = self.settings.get_anthropic_api_keys()
        if not api_keys:
            raise ClaudeAuthenticationError(
                "Anthropic API key is not configured. Set ANTHROPIC_API_KEY in backend/.env"
            )

        temp = temperature if temperature is not None else self.settings.gemini_temperature
        configured_models = self.settings.get_anthropic_models()
        models_to_try: List[str] = []
        for candidate in ([model] if model else []) + configured_models:
            if candidate and candidate not in models_to_try:
                models_to_try.append(candidate)

        strict_schema = _sanitize_json_schema_for_anthropic(response_schema.model_json_schema())
        system_prompt = (
            "You are the ESTD Editorial News Intelligence Engine. "
            "Follow all factual grounding instructions strictly without speculation or hallucination. "
            "Return ONLY a valid JSON object matching the required schema."
        )

        last_error: Optional[Exception] = None

        for key_idx, api_key in enumerate(api_keys):
            headers = self._build_headers(api_key)
            rotate_next_key = False

            for model_name in models_to_try:
                include_temp = self._supports_temperature(model_name)
                max_attempts = 2
                for attempt in range(1, max_attempts + 1):
                    payload: Dict[str, Any] = {
                        "model": model_name,
                        "max_tokens": self.settings.anthropic_max_tokens,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": prompt}],
                        "output_config": {
                            "format": {
                                "type": "json_schema",
                                "schema": strict_schema,
                            }
                        },
                    }
                    if include_temp:
                        payload["temperature"] = temp

                    try:
                        logger.info(
                            f"Calling Claude API | model='{model_name}' | key=#{key_idx + 1} | attempt={attempt}/{max_attempts}"
                        )
                        start_time = time.monotonic()
                        with httpx.Client(timeout=self.timeout) as client:
                            resp = client.post(ANTHROPIC_MESSAGES_URL, headers=headers, json=payload)
                        elapsed_ms = (time.monotonic() - start_time) * 1000

                        if resp.status_code == 200:
                            data = resp.json()
                            parsed_dict = self._extract_structured_payload(data)
                            validated = response_schema.model_validate(parsed_dict)
                            self.last_model_used = model_name
                            logger.info(
                                f"Claude API returned valid structured output in {elapsed_ms:.1f}ms via '{model_name}'"
                            )
                            return validated

                        safe_err = self.settings.mask_secret(resp.text)
                        err_lower = safe_err.lower()

                        # 1. Billing / credit balance exhaustion -> skip other models on same key immediately
                        if resp.status_code == 402 or any(
                            tok in err_lower
                            for tok in ("credit balance", "purchase credits", "billing", "spend limit")
                        ):
                            last_error = ClaudeBillingError(f"Claude billing/credit limit reached: {safe_err[:220]}")
                            logger.warning(f"Claude billing/credit limit on key #{key_idx + 1}: {safe_err[:180]}")
                            rotate_next_key = True
                            break

                        # 2. Authentication / workspace permission failure -> rotate key or fail fast
                        if resp.status_code in (401, 403):
                            last_error = ClaudeAuthenticationError(
                                f"Claude authentication failed ({resp.status_code}): {safe_err[:220]}"
                            )
                            logger.error(f"Claude auth failure on key #{key_idx + 1}: {safe_err[:180]}")
                            rotate_next_key = True
                            break

                        # 3. Model not found / invalid model -> cascade immediately to next Claude model
                        if resp.status_code == 404 or "not_found_error" in err_lower:
                            last_error = ClaudeModelError(model_name, safe_err[:220])
                            logger.warning(f"Claude model '{model_name}' unavailable: {safe_err[:180]}")
                            break

                        # 4. Deprecated temperature parameter on newer models -> strip temperature and retry once
                        if resp.status_code == 400 and "temperature" in err_lower and include_temp and attempt < max_attempts:
                            include_temp = False
                            continue

                        # 5. Rate limit (429) or Overload (529) or Server error (5xx)
                        if resp.status_code in (429, 500, 502, 503, 529):
                            retry_after_hdr = resp.headers.get("retry-after")
                            retry_after = (
                                float(retry_after_hdr)
                                if retry_after_hdr and retry_after_hdr.replace(".", "", 1).isdigit()
                                else None
                            )
                            last_error = ClaudeRateLimitError(
                                f"Claude HTTP {resp.status_code} on '{model_name}': {safe_err[:220]}",
                                retry_after=retry_after,
                            )
                            logger.warning(
                                f"Claude transient/limit error on '{model_name}' (HTTP {resp.status_code}): {safe_err[:160]}"
                            )
                            if attempt < max_attempts and (retry_after is None or retry_after <= 4.0):
                                time.sleep(retry_after if retry_after is not None else 1.5)
                                continue
                            break

                        # 6. Other 400 / validation / request errors
                        last_error = GenerationExecutionError(
                            f"Claude HTTP {resp.status_code} on '{model_name}': {safe_err[:220]}"
                        )
                        logger.warning(f"Claude error on '{model_name}' HTTP {resp.status_code}: {safe_err[:180]}")
                        break

                    except httpx.TimeoutException:
                        last_error = ClaudeTimeoutError(self.timeout)
                        logger.warning(f"Claude timeout on '{model_name}' after {self.timeout:.1f}s")
                        if attempt < max_attempts:
                            time.sleep(1.0)
                            continue
                        break
                    except httpx.RequestError as exc:
                        safe_msg = self.settings.mask_secret(str(exc))
                        last_error = ClaudeConnectionError(f"Claude connection error: {safe_msg}")
                        logger.warning(f"Claude connection error on '{model_name}': {safe_msg}")
                        if attempt < max_attempts:
                            time.sleep(1.0)
                            continue
                        break
                    except Exception as exc:
                        safe_msg = self.settings.mask_secret(str(exc))
                        last_error = GenerationExecutionError(f"Claude structured parse/execution error: {safe_msg}")
                        logger.warning(f"Claude parse/execution notice on '{model_name}': {safe_msg}")
                        break

                if rotate_next_key:
                    break

        if last_error:
            raise last_error
        raise GenerationExecutionError("Claude generation failed without a specific error.")

    def test_connectivity(self) -> Dict[str, Any]:
        """Perform a minimal non-destructive ping to verify Claude API connectivity."""
        api_key = self.settings.get_anthropic_api_key()
        if not api_key:
            raise ClaudeAuthenticationError("ANTHROPIC_API_KEY is not configured.")

        target_model = self.settings.anthropic_model
        headers = self._build_headers(api_key)
        payload = {
            "model": target_model,
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "Ping"}],
        }
        start = time.monotonic()
        try:
            with httpx.Client(timeout=min(20.0, self.timeout)) as client:
                resp = client.post(ANTHROPIC_MESSAGES_URL, headers=headers, json=payload)
            elapsed_ms = (time.monotonic() - start) * 1000
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "status": "connected",
                    "provider": "claude",
                    "model": target_model,
                    "latency_ms": round(elapsed_ms, 2),
                    "response_received": bool(data.get("content")),
                }
            safe_err = self.settings.mask_secret(resp.text)
            if resp.status_code in (401, 403):
                raise ClaudeAuthenticationError(f"Claude authentication failed: {safe_err[:200]}")
            if resp.status_code == 402 or "credit balance" in safe_err.lower():
                raise ClaudeBillingError(f"Claude credits exhausted: {safe_err[:200]}")
            if resp.status_code == 404:
                raise ClaudeModelError(target_model, safe_err[:200])
            raise ClaudeConnectionError(f"Claude HTTP {resp.status_code}: {safe_err[:200]}")
        except (ClaudeAuthenticationError, ClaudeBillingError, ClaudeModelError, ClaudeConnectionError):
            raise
        except httpx.TimeoutException:
            raise ClaudeTimeoutError(min(20.0, self.timeout))
        except Exception as exc:
            raise ClaudeConnectionError(self.settings.mask_secret(str(exc)))

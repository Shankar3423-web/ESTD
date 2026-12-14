"""High-speed Groq LPU Fallback Client for Step 7 Content Generation.

Activates automatically when Google Gemini encounters rate limits (429),
prepayment depletion (402), service unavailability (503), or network timeouts.
"""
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
    GenerationExecutionError,
)
from backend.step7_content_generation.schemas.generated_news import GeneratedNews

T = TypeVar("T", bound=BaseModel)

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
# Primary and secondary Groq models
GROQ_PRIMARY_MODEL = "openai/gpt-oss-120b"
GROQ_SECONDARY_MODEL = "openai/gpt-oss-20b"


class GroqFallbackClient:
    """Ultra-fast LPU inference fallback client using Groq OpenAI-compatible API."""

    def __init__(self, settings: Optional[GeminiSettings] = None, timeout: float = 25.0):
        self.settings = settings or get_gemini_settings()
        self.timeout = timeout
        self.last_model_used: Optional[str] = None

    def is_available(self) -> bool:
        """Check whether a Groq API key is configured."""
        return self.settings.has_groq_api_key()

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[T] = GeneratedNews,
        temperature: Optional[float] = None,
    ) -> T:
        """Call Groq LPU to generate structured JSON matching response_schema.

        Tries configured Groq API keys and primary/secondary models (120b -> 20b).
        """
        api_keys = self.settings.get_groq_api_keys()
        if not api_keys:
            raise GenerationExecutionError(
                "Groq fallback requested but GROQ_API_KEY is not configured in backend/.env"
            )

        temp = temperature if temperature is not None else 0.2

        # Build compact schema instructions to minimize token overhead while preserving strict compliance
        schema_json_str = json.dumps(response_schema.model_json_schema(), separators=(",", ":"))
        system_instruction = (
            "You are the ESTD Editorial News Synthesizer. You synthesize factual source information "
            "into structured editorial briefs without speculation or hallucination.\n"
            "CRITICAL: You MUST respond ONLY with a single valid JSON object strictly matching this JSON Schema:\n"
            f"{schema_json_str}\n"
            "Do not include any markdown formatting, markdown backticks (e.g. ```json), or text outside the JSON object."
        )

        models_to_try = [
            self.settings.groq_model or GROQ_PRIMARY_MODEL,
            GROQ_SECONDARY_MODEL,
        ]
        # Deduplicate while preserving order
        unique_models = []
        for m in models_to_try:
            if m not in unique_models:
                unique_models.append(m)

        last_error: Optional[Exception] = None

        for key_idx, api_key in enumerate(api_keys):
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "ESTD-NewsEngine/1.0",
            }
            for model_name in unique_models:
                max_out = 3072 if "20b" in model_name else 3584
                # Try standard budget first, then a tighter budget if Groq responds with HTTP 413
                budgets = [(7400, max_out), (6200, 2560)]
                for attempt_idx, (token_budget, output_cap) in enumerate(budgets):
                    try:
                        fitted_prompt = self._fit_prompt_to_budget(
                            system_instruction=system_instruction,
                            prompt=prompt,
                            max_output_tokens=output_cap,
                            total_budget_tokens=token_budget,
                        )
                        logger.info(
                            f"[Groq Fallback] Dispatching generation to Groq LPU model '{model_name}' (key #{key_idx + 1})..."
                        )
                        payload = {
                            "model": model_name,
                            "messages": [
                                {"role": "system", "content": system_instruction},
                                {"role": "user", "content": fitted_prompt},
                            ],
                            "temperature": temp,
                            "max_tokens": output_cap,
                            "response_format": {"type": "json_object"},
                        }

                        start_time = time.monotonic()
                        with httpx.Client(timeout=self.timeout) as client:
                            resp = client.post(GROQ_API_URL, headers=headers, json=payload)

                        elapsed_ms = (time.monotonic() - start_time) * 1000

                        if resp.status_code == 200:
                            data = resp.json()
                            choices = data.get("choices", [])
                            if not choices:
                                raise GenerationExecutionError("Groq returned empty choices.")

                            raw_content = choices[0].get("message", {}).get("content", "").strip()
                            logger.info(
                                f"[Groq Fallback] Inference completed in {elapsed_ms:.1f}ms via {model_name}."
                            )

                            # Strip code fences if model enclosed JSON in ```json ... ```
                            cleaned_content = re.sub(r"^```(?:json)?\s*", "", raw_content, flags=re.MULTILINE)
                            cleaned_content = re.sub(r"\s*```$", "", cleaned_content, flags=re.MULTILINE).strip()

                            parsed_obj = json.loads(cleaned_content)
                            validated = response_schema.model_validate(parsed_obj)
                            self.last_model_used = model_name
                            return validated

                        # If non-200, check code
                        safe_err = self.settings.mask_secret(resp.text)
                        logger.warning(
                            f"[Groq Fallback] Model '{model_name}' key #{key_idx + 1} returned status {resp.status_code}: {safe_err[:120]}"
                        )
                        last_error = GenerationExecutionError(f"Groq {model_name} HTTP {resp.status_code}: {safe_err}")

                        if resp.status_code in (400, 413) and attempt_idx == 0:
                            continue
                        if resp.status_code == 429:
                            # If TPD exhausted or long cooldown, fail fast so router can switch to Gemini
                            if any(tok in safe_err.lower() for tok in ("tokens per day", "per day", "daily")):
                                break
                            retry_after = resp.headers.get("Retry-After")
                            if retry_after and retry_after.replace(".", "", 1).isdigit():
                                wait_val = float(retry_after)
                                if wait_val > 10.0:
                                    break
                                time.sleep(wait_val)
                            else:
                                time.sleep(3.0)
                        break

                    except Exception as exc:
                        safe_msg = self.settings.mask_secret(str(exc))
                        logger.warning(f"[Groq Fallback] Attempt with model '{model_name}' notice: {safe_msg}")
                        last_error = exc
                        break

        # If all keys & models failed, raise last error
        raise GenerationExecutionError(f"All Groq fallback models failed: {last_error}")

    @staticmethod
    def _fit_prompt_to_budget(
        system_instruction: str,
        prompt: str,
        max_output_tokens: int,
        total_budget_tokens: int = 7400,
    ) -> str:
        """Trim oversized prompts so input tokens + max_tokens fit within Groq TPM limits."""
        chars_per_token = 3.3
        system_tokens = int(len(system_instruction) / chars_per_token) + 60
        available_prompt_tokens = max(600, total_budget_tokens - system_tokens - max_output_tokens)
        max_prompt_chars = int(available_prompt_tokens * chars_per_token)
        if len(prompt) <= max_prompt_chars:
            return prompt

        marker = "\n[...source excerpt truncated to fit token budget...]\n"
        keep_tail = min(600, max_prompt_chars // 5)
        keep_head = max(400, max_prompt_chars - keep_tail - len(marker))
        return prompt[:keep_head] + marker + prompt[-keep_tail:]

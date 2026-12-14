"""Configuration settings for Step 7 Gemini AI Content Generation."""
from functools import lru_cache
import re
from typing import Any, Dict, List, Optional

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.common.config.settings import ENV_FILE_PATH
from backend.step7_content_generation.exceptions import GeminiConfigurationError


class GeminiSettings(BaseSettings):
    """Centralized configuration for Google Gemini AI generation."""

    # Anthropic Claude Primary & Fallback Settings
    anthropic_api_key: Optional[SecretStr] = Field(default=None, alias="ANTHROPIC_API_KEY")
    anthropic_api_keys: Optional[SecretStr] = Field(default=None, alias="ANTHROPIC_API_KEYS")
    anthropic_workspace_id: Optional[str] = Field(default=None, alias="ANTHROPIC_WORKSPACE_ID")
    anthropic_model: str = Field(default="claude-haiku-5-5", alias="ANTHROPIC_MODEL")
    anthropic_fallback_models: str = Field(
        default="claude-sonnet-5-5",
        alias="ANTHROPIC_FALLBACK_MODELS",
    )
    anthropic_max_tokens: int = Field(
        default=8192,
        alias="ANTHROPIC_MAX_TOKENS",
        ge=512,
        le=16384,
    )
    anthropic_timeout_seconds: float = Field(
        default=60.0,
        alias="ANTHROPIC_TIMEOUT_SECONDS",
        gt=0.0,
        le=180.0,
    )
    ai_provider_order: str = Field(default="claude,groq,gemini", alias="AI_PROVIDER_ORDER")

    # Gemini API Key(s) loaded from backend/.env
    gemini_api_key: Optional[SecretStr] = Field(default=None, alias="GEMINI_API_KEY")
    gemini_api_keys: Optional[SecretStr] = Field(default=None, alias="GEMINI_API_KEYS")

    # Selected Model Name (fast, stable structured-output Gemini Flash)
    gemini_model: str = Field(default="gemini-3-flash-preview", alias="GEMINI_MODEL")

    # Groq Fallback API Key(s) loaded from backend/.env
    groq_api_key: Optional[SecretStr] = Field(default=None, alias="GROQ_API_KEY")
    groq_api_keys: Optional[SecretStr] = Field(default=None, alias="GROQ_API_KEYS")

    # Groq Fallback Model Name
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")

    # Temperature for generation (lower temperature = higher factual adherence)
    gemini_temperature: float = Field(
        default=0.2,
        alias="GEMINI_TEMPERATURE",
        ge=0.0,
        le=2.0,
    )

    # Maximum token count for output
    gemini_max_output_tokens: int = Field(
        default=8192,
        alias="GEMINI_MAX_OUTPUT_TOKENS",
        ge=512,
        le=8192,
    )

    # Maximum client retries for transient failures
    gemini_max_retries: int = Field(
        default=2,
        alias="GEMINI_MAX_RETRIES",
        ge=0,
        le=5,
    )

    # Timeout in seconds for API calls
    gemini_timeout_seconds: float = Field(
        default=60.0,
        alias="GEMINI_TIMEOUT_SECONDS",
        gt=0.0,
        le=120.0,
    )

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @staticmethod
    def _split_keys(raw: Optional[SecretStr]) -> List[str]:
        if not raw:
            return []
        val = raw.get_secret_value().strip()
        if not val:
            return []
        return [k.strip() for k in re.split(r"[,;\s]+", val) if k.strip()]

    def get_gemini_api_keys(self) -> List[str]:
        """Return deduplicated ordered list of configured Gemini API keys."""
        keys: List[str] = []
        for k in self._split_keys(self.gemini_api_key) + self._split_keys(self.gemini_api_keys):
            if k not in keys:
                keys.append(k)
        return keys

    def get_gemini_api_key(self) -> str:
        """Return primary Gemini API key or raise GeminiConfigurationError if absent.

        Note: The returned secret must never be logged or serialized.
        """
        keys = self.get_gemini_api_keys()
        if not keys:
            raise GeminiConfigurationError(
                "Gemini API key is not configured. Please set GEMINI_API_KEY in backend/.env"
            )
        return keys[0]

    def has_api_key(self) -> bool:
        """Check if at least one Gemini API key is configured without exposing it."""
        return len(self.get_gemini_api_keys()) > 0

    def get_anthropic_api_keys(self) -> List[str]:
        """Return deduplicated ordered list of configured Anthropic API keys."""
        keys: List[str] = []
        for k in self._split_keys(self.anthropic_api_key) + self._split_keys(self.anthropic_api_keys):
            if k not in keys:
                keys.append(k)
        return keys

    def get_anthropic_api_key(self) -> Optional[str]:
        """Return primary Anthropic API key if configured."""
        keys = self.get_anthropic_api_keys()
        return keys[0] if keys else None

    def has_anthropic_api_key(self) -> bool:
        """Check if at least one Anthropic Claude API key is configured."""
        return len(self.get_anthropic_api_keys()) > 0

    def get_anthropic_models(self) -> List[str]:
        """Return ordered deduplicated list of Claude models (primary -> fallbacks)."""
        raw_fallbacks = [
            m.strip()
            for m in re.split(r"[,;\s]+", self.anthropic_fallback_models or "")
            if m.strip()
        ]
        models: List[str] = []
        for m in [self.anthropic_model.strip(), *raw_fallbacks]:
            if m and m not in models:
                models.append(m)
        return models or ["claude-haiku-5-5", "claude-sonnet-5-5"]

    def get_provider_order(self) -> List[str]:
        """Return ordered list of AI providers (default: claude -> groq -> gemini)."""
        order = [
            p.strip().lower()
            for p in re.split(r"[,;\s]+", self.ai_provider_order or "")
            if p.strip()
        ]
        return order or ["claude", "groq", "gemini"]

    def get_groq_api_keys(self) -> List[str]:
        """Return deduplicated ordered list of configured Groq API keys."""
        keys: List[str] = []
        for k in self._split_keys(self.groq_api_key) + self._split_keys(self.groq_api_keys):
            if k not in keys:
                keys.append(k)
        return keys

    def get_groq_api_key(self) -> Optional[str]:
        """Return primary Groq API key if configured."""
        keys = self.get_groq_api_keys()
        return keys[0] if keys else None

    def has_groq_api_key(self) -> bool:
        """Check if at least one Groq fallback API key is configured."""
        return len(self.get_groq_api_keys()) > 0

    def mask_secret(self, text: str) -> str:
        """Sanitize any occurrence of API keys from a string or log message."""
        if not text:
            return ""
        for raw_ant in self.get_anthropic_api_keys():
            if len(raw_ant) > 4:
                text = text.replace(raw_ant, "[REDACTED_ANTHROPIC_KEY]")
        for raw_key in self.get_gemini_api_keys():
            if len(raw_key) > 4:
                text = text.replace(raw_key, "[REDACTED_API_KEY]")
        for raw_groq in self.get_groq_api_keys():
            if len(raw_groq) > 4:
                text = text.replace(raw_groq, "[REDACTED_GROQ_KEY]")
        # Generic API key pattern matching
        text = re.sub(r"sk-ant-[0-9A-Za-z-_]{20,}", "[REDACTED_ANTHROPIC_KEY]", text)
        text = re.sub(r"AIza[0-9A-Za-z-_]{35}", "[REDACTED_API_KEY]", text)
        text = re.sub(r"AQ\.[0-9A-Za-z-_]{20,}", "[REDACTED_API_KEY]", text)
        text = re.sub(r"gsk_[0-9A-Za-z-_]{30,}", "[REDACTED_GROQ_KEY]", text)
        return text

    def get_safe_config_summary(self) -> Dict[str, Any]:
        """Return non-sensitive configuration summary suitable for health checks and logs."""
        return {
            "provider_order": self.get_provider_order(),
            "anthropic_configured": self.has_anthropic_api_key(),
            "anthropic_model": self.anthropic_model,
            "anthropic_fallback_models": self.get_anthropic_models()[1:],
            "anthropic_workspace_configured": bool((self.anthropic_workspace_id or "").strip()),
            "api_key_configured": self.has_api_key(),
            "model": self.gemini_model,
            "groq_configured": self.has_groq_api_key(),
            "groq_model": self.groq_model,
            "temperature": self.gemini_temperature,
            "max_retries": self.gemini_max_retries,
            "timeout_seconds": self.gemini_timeout_seconds,
            "max_output_tokens": self.gemini_max_output_tokens,
        }


@lru_cache()
def get_gemini_settings() -> GeminiSettings:
    """Return cached singleton instance of GeminiSettings."""
    return GeminiSettings()

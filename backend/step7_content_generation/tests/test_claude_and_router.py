"""Unit tests for ClaudeClient, AIRouterClient (Claude -> Groq -> Gemini), and scheduler settings."""
from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from backend.common.config.settings import Settings
from backend.step7_content_generation.client.ai_router_client import AIRouterClient
from backend.step7_content_generation.client.claude_client import (
    STRUCTURED_TOOL_NAME,
    ClaudeClient,
    _sanitize_json_schema_for_anthropic,
)
from backend.step7_content_generation.schemas.generated_news import GeneratedNews
from backend.step7_content_generation.config.gemini_settings import GeminiSettings
from backend.step7_content_generation.exceptions import (
    ClaudeBillingError,
    ClaudeRateLimitError,
    GenerationExecutionError,
)


class SampleOutput(BaseModel):
    headline: str
    summary: str


@pytest.fixture
def multi_provider_settings():
    return GeminiSettings(
        anthropic_api_key=SecretStr("sk-ant-usr-FakeTestKey1234567890abcdefg"),
        anthropic_workspace_id="wrkspc_test_123",
        anthropic_model="claude-haiku-5-5",
        anthropic_fallback_models="claude-sonnet-5-5",
        groq_api_key=SecretStr("gsk_fake_key_for_testing_only_1234567890"),
        groq_model="openai/gpt-oss-120b",
        gemini_api_key=SecretStr("AQ.FakeGeminiTestKey1234567890abcdef"),
        gemini_model="gemini-3-flash-preview",
        ai_provider_order="claude,groq,gemini",
    )


def test_settings_scheduler_and_step7_alignment():
    """Verify .env / Settings load the aligned 5-per-category / 25-per-run schedule."""
    s = Settings()
    assert s.scheduler_interval_hours == 2
    assert s.scheduler_articles_per_category == 5
    assert s.step7_max_per_run == 25


def test_gemini_settings_anthropic_and_masking(multi_provider_settings):
    """Verify Anthropic config helpers and masking of sk-ant- and AQ. secrets."""
    assert multi_provider_settings.get_anthropic_models() == [
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
    ]
    assert multi_provider_settings.get_provider_order() == ["claude", "groq", "gemini"]

    raw_ant = multi_provider_settings.get_anthropic_api_key()
    raw_gem = multi_provider_settings.get_gemini_api_key()
    leaked = f"ant={raw_ant} gem={raw_gem}"
    masked = multi_provider_settings.mask_secret(leaked)
    assert raw_ant not in masked
    assert raw_gem not in masked
    assert "[REDACTED_ANTHROPIC_KEY]" in masked
    assert "[REDACTED_API_KEY]" in masked


def test_claude_client_sends_workspace_header_and_parses_output(multi_provider_settings):
    """ClaudeClient sends anthropic-workspace-id, omits temperature on 5.x, and parses output_config JSON."""
    resp_200 = MagicMock(spec=httpx.Response, status_code=200)
    resp_200.json.return_value = {
        "content": [
            {"type": "thinking", "thinking": ""},
            {"type": "text", "text": '{"headline": "Claude Test", "summary": "Verified summary"}'},
        ]
    }
    mock_http = MagicMock()
    mock_http.__enter__ = MagicMock(return_value=mock_http)
    mock_http.__exit__ = MagicMock(return_value=False)
    mock_http.post.return_value = resp_200

    client = ClaudeClient(settings=multi_provider_settings)
    with patch("httpx.Client", return_value=mock_http):
        res = client.generate_structured(prompt="Test", response_schema=SampleOutput)

    assert res.headline == "Claude Test"
    assert client.last_model_used == "claude-haiku-5-5"
    call_kwargs = mock_http.post.call_args.kwargs
    assert call_kwargs["headers"]["anthropic-workspace-id"] == "wrkspc_test_123"
    assert call_kwargs["json"]["model"] == "claude-haiku-5-5"
    assert "temperature" not in call_kwargs["json"]
    assert call_kwargs["json"]["output_config"]["format"]["type"] == "json_schema"


def test_claude_client_cascades_haiku_to_sonnet_on_429(multi_provider_settings):
    """On 429 from claude-haiku-5-5, ClaudeClient cascades to claude-sonnet-5-5."""
    resp_429 = MagicMock(
        spec=httpx.Response,
        status_code=429,
        text='{"error":{"type":"rate_limit_error","message":"Rate limit"}}',
        headers={},
    )
    resp_200 = MagicMock(spec=httpx.Response, status_code=200)
    resp_200.json.return_value = {
        "content": [
            {
                "type": "tool_use",
                "name": STRUCTURED_TOOL_NAME,
                "input": {"headline": "Sonnet Fallback", "summary": "From Sonnet 5.5"},
            }
        ]
    }

    mock_http = MagicMock()
    mock_http.__enter__ = MagicMock(return_value=mock_http)
    mock_http.__exit__ = MagicMock(return_value=False)
    # 2 attempts for haiku-5-5, then 1 attempt for sonnet-5-5
    mock_http.post.side_effect = [resp_429, resp_429, resp_200]

    client = ClaudeClient(settings=multi_provider_settings)
    with patch("time.sleep"), patch("httpx.Client", return_value=mock_http):
        res = client.generate_structured(prompt="Test", response_schema=SampleOutput)

    assert res.headline == "Sonnet Fallback"
    assert client.last_model_used == "claude-sonnet-5-5"
    models_called = [c.kwargs["json"]["model"] for c in mock_http.post.call_args_list]
    assert models_called == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]


def test_claude_client_fails_fast_on_billing_402(multi_provider_settings):
    """On 402/credit exhaustion, ClaudeClient does not retry claude-sonnet-5-5 on same workspace."""
    resp_402 = MagicMock(
        spec=httpx.Response,
        status_code=402,
        text='{"error":{"message":"Your credit balance is too low"}}',
        headers={},
    )
    mock_http = MagicMock()
    mock_http.__enter__ = MagicMock(return_value=mock_http)
    mock_http.__exit__ = MagicMock(return_value=False)
    mock_http.post.return_value = resp_402

    client = ClaudeClient(settings=multi_provider_settings)
    with pytest.raises(ClaudeBillingError):
        with patch("httpx.Client", return_value=mock_http):
            client.generate_structured(prompt="Test", response_schema=SampleOutput)

    assert mock_http.post.call_count == 1


def test_ai_router_strict_order_claude_then_groq_then_gemini(multi_provider_settings):
    """AIRouterClient fails over Claude -> Groq -> Gemini without looping Gemini back to Groq."""
    claude_mock = MagicMock(spec=ClaudeClient)
    claude_mock.is_available.return_value = True
    claude_mock.generate_structured.side_effect = ClaudeRateLimitError("Haiku+Sonnet exhausted")

    groq_mock = MagicMock()
    groq_mock.is_available.return_value = True
    groq_mock.last_model_used = "openai/gpt-oss-120b"
    groq_mock.generate_structured.return_value = SampleOutput(
        headline="Groq Output", summary="From Groq"
    )

    gemini_mock = MagicMock()
    gemini_mock.settings = multi_provider_settings

    router = AIRouterClient(
        settings=multi_provider_settings,
        claude_client=claude_mock,
        groq_client=groq_mock,
        gemini_client=gemini_mock,
    )
    res = router.generate_structured(prompt="Test", response_schema=SampleOutput)
    assert res.headline == "Groq Output"
    assert router.last_provider_used == "groq"
    assert router.last_model_used == "openai/gpt-oss-120b"
    gemini_mock.generate_structured.assert_not_called()

    # Now fail Groq too -> must route to Gemini
    groq_mock.generate_structured.side_effect = GenerationExecutionError("Groq 8k TPM exhausted")
    gemini_mock.last_model_used = "gemini-3-flash-preview"
    gemini_mock.generate_structured.return_value = SampleOutput(
        headline="Gemini Output", summary="From Gemini"
    )
    res2 = router.generate_structured(prompt="Test", response_schema=SampleOutput)
    assert res2.headline == "Gemini Output"
    assert router.last_provider_used == "gemini"
    assert router.last_model_used == "gemini-3-flash-preview"


def test_ai_router_default_gemini_disables_internal_groq_loop(multi_provider_settings):
    """Default AIRouterClient creates Tier 3 GeminiClient with enable_groq_fallback=False."""
    router = AIRouterClient(settings=multi_provider_settings)
    assert router.gemini_client.enable_groq_fallback is False
    assert router.gemini_client.groq_fallback is None


def test_anthropic_schema_sanitizer_preserves_title_property():
    """Ensure schema sanitization preserves 'title' property on GeneratedNews and TldrBullet."""
    sanitized = _sanitize_json_schema_for_anthropic(GeneratedNews.model_json_schema())
    assert "title" in sanitized["properties"]
    assert "title" in sanitized["$defs"]["TldrBullet"]["properties"]

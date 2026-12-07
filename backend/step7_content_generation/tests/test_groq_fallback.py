"""Unit tests for GroqFallbackClient token budgeting and 413 handling."""
import json
from unittest.mock import MagicMock, patch
import httpx
from pydantic import BaseModel, SecretStr

from backend.step7_content_generation.client.groq_fallback_client import GroqFallbackClient
from backend.step7_content_generation.config.gemini_settings import GeminiSettings


class SimpleSchema(BaseModel):
    headline: str
    summary: str


def test_groq_fit_prompt_to_budget_trims_oversized_prompt():
    """Oversized prompts are trimmed cleanly below Groq's 8000 TPM budget."""
    system_inst = "S" * 1800
    huge_prompt = "HEADER\n" + ("word " * 5000) + "\nEND_INSTRUCTION"
    fitted = GroqFallbackClient._fit_prompt_to_budget(
        system_instruction=system_inst,
        prompt=huge_prompt,
        max_output_tokens=3072,
        total_budget_tokens=7400,
    )
    assert len(fitted) < len(huge_prompt)
    assert fitted.startswith("HEADER")
    assert fitted.endswith("END_INSTRUCTION")
    assert "truncated to fit token budget" in fitted


def test_groq_retries_with_tighter_budget_on_413():
    """A 413 response on the first attempt triggers a tighter budget retry on the same model."""
    settings = GeminiSettings(
        gemini_api_key=SecretStr("AIzaSyFakeKeyForTesting1234567890abcde"),
        groq_api_key=SecretStr("gsk_fake_key_for_testing_only_12345"),
        groq_model="openai/gpt-oss-20b",
    )
    client = GroqFallbackClient(settings=settings)

    ok_body = {
        "choices": [
            {"message": {"content": json.dumps({"headline": "Test Title", "summary": "Test Summary"})}}
        ]
    }
    resp_413 = MagicMock(spec=httpx.Response, status_code=413, text='{"error":"Request too large"}')
    resp_200 = MagicMock(spec=httpx.Response, status_code=200)
    resp_200.json.return_value = ok_body

    mock_http_client = MagicMock()
    mock_http_client.__enter__ = MagicMock(return_value=mock_http_client)
    mock_http_client.__exit__ = MagicMock(return_value=False)
    mock_http_client.post.side_effect = [resp_413, resp_200]

    with patch("httpx.Client", return_value=mock_http_client):
        result = client.generate_structured(
            prompt="HEADER\n" + ("article text " * 2500) + "\nEND",
            response_schema=SimpleSchema,
        )

    assert result.headline == "Test Title"
    assert mock_http_client.post.call_count == 2
    first_payload = mock_http_client.post.call_args_list[0].kwargs["json"]
    second_payload = mock_http_client.post.call_args_list[1].kwargs["json"]
    assert second_payload["max_tokens"] < first_payload["max_tokens"]
    assert len(second_payload["messages"][1]["content"]) < len(first_payload["messages"][1]["content"])

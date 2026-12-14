"""Unit tests for ESTD pipeline optimizations, registry hygiene, MCP pooling, and AI resilience."""
import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from backend.common.constants.categories import VALID_CATEGORIES
from backend.pipeline.orchestrator import PipelineOrchestrator
from backend.step1_source_collection.models.news_item import NewsItem
from backend.step1_source_collection.rss.sources.registry import DEFAULT_RSS_SOURCES
from backend.step2_article_extraction.fetchers.article_fetcher import ArticleFetcher
from backend.step6_mcp.exceptions import MCPConnectionError
from backend.step6_mcp.services.mcp_service import MCPService
from backend.step7_content_generation.client.ai_router_client import AIRouterClient
from backend.step7_content_generation.client.claude_client import ClaudeClient
from backend.step7_content_generation.config.gemini_settings import GeminiSettings
from backend.step7_content_generation.exceptions import ClaudeBillingError


class _SampleOut(BaseModel):
    headline: str
    summary: str


def test_rss_registry_has_no_duplicate_source_ids_and_clean_entertainment():
    """DEFAULT_RSS_SOURCES must have unique source_ids and disable general news feeds in Entertainment."""
    source_ids = [s.source_id for s in DEFAULT_RSS_SOURCES]
    assert len(source_ids) == len(set(source_ids))

    by_id = {s.source_id: s for s in DEFAULT_RSS_SOURCES}
    assert by_id["oneindia_hindi"].enabled is False
    assert by_id["oneindia_telugu"].enabled is False
    assert by_id["the_hindu_business"].enabled is True
    assert by_id["livemint_markets"].enabled is True


@pytest.mark.asyncio
async def test_article_fetcher_retries_403_with_fallback_headers():
    """ArticleFetcher retries HTTP 403 once with alternate browser headers and returns HTML on 200."""
    resp_403 = MagicMock(spec=httpx.Response, status_code=403, is_error=True, reason_phrase="Forbidden")
    resp_200 = MagicMock(
        spec=httpx.Response,
        status_code=200,
        is_error=False,
        content=b"<html><body><p>Full business article text.</p></body></html>",
        headers={"content-type": "text/html; charset=utf-8"},
        text="<html><body><p>Full business article text.</p></body></html>",
    )

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.get = AsyncMock(side_effect=[resp_403, resp_200])

    fetcher = ArticleFetcher(client=mock_client)
    html = await fetcher.fetch_html("https://businessnewswales.com/some-article/")

    assert "Full business article text." in html
    assert mock_client.get.call_count == 2
    first_ua = mock_client.get.call_args_list[0].kwargs["headers"]["User-Agent"]
    second_ua = mock_client.get.call_args_list[1].kwargs["headers"]["User-Agent"]
    assert first_ua != second_ua


def test_mcp_service_pools_postgres_client_and_reconnects_on_failure():
    """MCPService reuses a single PostgresMCPClient across queries and reconnects on MCPConnectionError."""
    mock_pg_1 = MagicMock()
    mock_pg_1._proc = None
    mock_pg_1._is_initialized = True
    mock_pg_1.execute_query.side_effect = [
        [{"id": 1}],
        [{"id": 2}],
        MCPConnectionError("postgres", "broken pipe"),
    ]

    mock_pg_2 = MagicMock()
    mock_pg_2._proc = None
    mock_pg_2._is_initialized = True
    mock_pg_2.execute_query.return_value = [{"id": 3}]

    service = MCPService()
    with patch("backend.step6_mcp.services.mcp_service.PostgresMCPClient", side_effect=[mock_pg_1, mock_pg_2]) as cls_mock:
        r1 = service.query_knowledge_source("SELECT 1;")
        r2 = service.query_knowledge_source("SELECT 2;")
        r3 = service.query_knowledge_source("SELECT 3;")

    assert r1 == [{"id": 1}]
    assert r2 == [{"id": 2}]
    assert r3 == [{"id": 3}]
    assert cls_mock.call_count == 2
    mock_pg_1.connect.assert_called_once()
    mock_pg_2.connect.assert_called_once()
    service.close()


def test_claude_extract_payload_repairs_unescaped_newlines_and_detects_truncation():
    """ClaudeClient repairs raw newlines inside JSON strings and flags max_tokens truncation clearly."""
    raw_with_literal_newline = '{"headline": "Title\nLine2", "summary": "Clean"}'
    parsed = ClaudeClient._extract_structured_payload(
        {"content": [{"type": "text", "text": raw_with_literal_newline}]}
    )
    assert parsed["headline"] == "Title\nLine2"

    with pytest.raises(Exception, match="truncated at max_tokens"):
        ClaudeClient._extract_structured_payload(
            {
                "stop_reason": "max_tokens",
                "content": [{"type": "text", "text": '{"headline": "Unterminated'}],
            }
        )


def test_ai_router_cooldown_skips_exhausted_provider():
    """AIRouterClient places billing/rate-limited providers into cooldown so subsequent calls skip them."""
    settings = GeminiSettings(
        anthropic_api_key=SecretStr("sk-ant-usr-FakeTestKey1234567890abcdefg"),
        groq_api_key=SecretStr("gsk_fake_key_for_testing_only_1234567890"),
        gemini_api_key=SecretStr("AQ.FakeGeminiTestKey1234567890abcdef"),
        ai_provider_order="claude,groq,gemini",
    )
    assert settings.anthropic_max_tokens == 8192

    claude_mock = MagicMock(spec=ClaudeClient)
    claude_mock.is_available.return_value = True
    claude_mock.generate_structured.side_effect = ClaudeBillingError("credit balance exhausted")

    groq_mock = MagicMock()
    groq_mock.is_available.return_value = True
    groq_mock.last_model_used = "openai/gpt-oss-120b"
    groq_mock.generate_structured.return_value = _SampleOut(headline="Groq OK", summary="Summary")

    gemini_mock = MagicMock()
    gemini_mock.settings = settings

    router = AIRouterClient(
        settings=settings,
        claude_client=claude_mock,
        groq_client=groq_mock,
        gemini_client=gemini_mock,
    )

    router.generate_structured(prompt="First", response_schema=_SampleOut)
    router.generate_structured(prompt="Second", response_schema=_SampleOut)

    # Claude should only be called once because 402 placed it in cooldown
    assert claude_mock.generate_structured.call_count == 1
    assert groq_mock.generate_structured.call_count == 2


def test_pre_scrape_filter_removes_stubs_batch_dups_and_db_urls():
    """_filter_candidates_before_scrape drops /videoshow/ stubs, batch dups, and DB URLs before scraping."""
    now = datetime.now(timezone.utc).isoformat()
    items = [
        NewsItem(
            title="Video Stub",
            url="https://economictimes.indiatimes.com/news/videoshow/12345.cms",
            source_name="ET",
            source_type="rss",
            category="Business & Finance",
            collected_at=now,
        ),
        NewsItem(
            title="Existing DB Article",
            url="https://example.com/already-in-db",
            source_name="Example",
            source_type="rss",
            category="Business & Finance",
            collected_at=now,
        ),
        NewsItem(
            title="Shared Article Dev",
            url="https://businessnewswales.com/innovation-plan/",
            source_name="BNW",
            source_type="newsdata",
            category="Developments",
            collected_at=now,
        ),
        NewsItem(
            title="Shared Article Biz",
            url="https://businessnewswales.com/innovation-plan/?utm_source=feed",
            source_name="BNW",
            source_type="newsdata",
            category="Business & Finance",
            collected_at=now,
        ),
        NewsItem(
            title="Fresh Biz Article",
            url="https://livemint.com/markets/fresh-story-2026",
            source_name="LiveMint",
            source_type="rss",
            category="Business & Finance",
            collected_at=now,
        ),
    ]

    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_query.filter.return_value.all.side_effect = [
        [("https://example.com/already-in-db",)],
        [],
    ]
    mock_session.query.return_value = mock_query
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_session
    mock_ctx.__exit__.return_value = False

    with patch("backend.pipeline.orchestrator.get_db_session", return_value=mock_ctx):
        filtered, db_skipped, stubs_skipped = PipelineOrchestrator._filter_candidates_before_scrape(
            items, list(VALID_CATEGORIES)
        )

    assert stubs_skipped == 1
    assert db_skipped == 1
    assert [i.title for i in filtered["Developments"]] == ["Shared Article Dev"]
    assert [i.title for i in filtered["Business & Finance"]] == ["Fresh Biz Article"]


@pytest.mark.asyncio
async def test_pipeline_skips_when_advisory_lock_held():
    """PipelineOrchestrator exits cleanly as SKIPPED_CONCURRENT_LOCK when another instance holds the DB lock."""
    orch = PipelineOrchestrator()
    with patch.object(PipelineOrchestrator, "_acquire_pipeline_advisory_lock", return_value=(None, False)):
        job = orch.create_job(target_per_category=1)
        await asyncio.sleep(0.05)

    assert job.current_step == "SKIPPED_CONCURRENT_LOCK"
    assert job.progress == 100
    assert "advisory" in (job.last_error or "").lower() or "currently executing" in (job.last_error or "").lower()

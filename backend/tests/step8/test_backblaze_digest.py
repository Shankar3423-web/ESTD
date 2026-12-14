"""Unit tests for Backblaze B2 storage service and Markdown/JSON digest formatting."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from backend.common.config.settings import Settings
from backend.step8_backblaze_output.services.backblaze_service import BackblazeStorageService
from backend.step8_backblaze_output.services.digest_formatter import DigestFormatter


def _make_sample_article(idx: int, category: str = "Tech"):
    return SimpleNamespace(
        id=idx,
        title=f"Sample {category} Story #{idx}",
        slug=f"sample-{category.lower()}-{idx}",
        category=category,
        subcategory="Artificial Intelligence",
        source_name="ESTD Wire",
        source_type="rss",
        url=f"https://example.com/{idx}",
        canonical_url=f"https://example.com/{idx}",
        published_at=datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc),
        source_published_at=datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc),
        created_at=datetime(2026, 12, 7, 5, 10, tzinfo=timezone.utc),
        qa_status="APPROVED",
        description=f"Concise executive brief for story {idx}.",
        content=f"Detailed synthesized coverage for story {idx} across {category}.",
        entities={"organizations": ["ESTD"]},
        likes_count=idx,
    )


def test_backblaze_build_object_key_sanitizes_category():
    settings = Settings(
        B2_PREFIX="estd/daily-digests",
        B2_FILE_FORMAT="md",
    )
    svc = BackblazeStorageService(settings=settings)
    key = svc.build_object_key("Business & Finance", "2026-12-07")
    assert key == "estd/daily-digests/2026-12-07/Business-and-Finance/ESTD-Daily-Digest-Business-and-Finance-2026-12-07.md"


def test_digest_formatter_markdown_and_json():
    articles = [_make_sample_article(1, "Sports"), _make_sample_article(2, "Sports")]
    digest_day = date(2026, 12, 7)

    md_text = DigestFormatter.format_for_storage("Sports", digest_day, articles, file_format="md")
    assert "# ESTD Daily Digest — Sports" in md_text
    assert "Sample Sports Story #1" in md_text
    assert "Stories Included:** 2" in md_text

    json_text = DigestFormatter.format_for_storage("Sports", digest_day, articles, file_format="json")
    assert '"category": "Sports"' in json_text
    assert '"article_count": 2' in json_text

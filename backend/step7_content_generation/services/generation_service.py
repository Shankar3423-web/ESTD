"""Core service for transforming knowledge-source articles into validated ESTD news."""
import re
import time
from typing import Optional
from urllib.parse import urlparse

from backend.common.constants.categories import ESTDCategory
from backend.common.logging.logger import logger
from backend.step7_content_generation.client.ai_router_client import AIRouterClient
from backend.step7_content_generation.client.gemini_client import GeminiClient
from backend.step7_content_generation.config.gemini_settings import (
    GeminiSettings,
    get_gemini_settings,
)
from backend.step7_content_generation.prompts.news_generation_prompt import (
    build_news_generation_prompt,
)
from backend.step7_content_generation.schemas.generated_news import GeneratedNews
from backend.step7_content_generation.validators.generation_validator import (
    GenerationValidator,
)


def clean_source_display_name(source_name: Optional[str], source_url: str = "") -> str:
    """Convert raw URL source names (e.g. 'https://telugu.oneindia.com') to readable publisher names."""
    raw = (source_name or "").strip()
    if raw and not raw.lower().startswith(("http://", "https://")):
        return raw

    candidate = raw or (source_url or "").strip()
    if not candidate:
        return "Verified Source"

    try:
        host = urlparse(candidate).netloc.lower().lstrip("www.")
        known = {
            "telugu.oneindia.com": "OneIndia Telugu",
            "hindi.oneindia.com": "OneIndia Hindi",
            "tamil.oneindia.com": "OneIndia Tamil",
            "kannada.oneindia.com": "OneIndia Kannada",
            "malayalam.oneindia.com": "OneIndia Malayalam",
            "oneindia.com": "OneIndia",
            "indianexpress.com": "The Indian Express",
            "thehindu.com": "The Hindu",
            "livemint.com": "mint",
            "economictimes.indiatimes.com": "The Economic Times",
            "timesofindia.indiatimes.com": "The Times of India",
            "indiatoday.in": "India Today",
            "bbc.com": "BBC News",
            "bbc.co.uk": "BBC News",
            "reuters.com": "Reuters",
        }
        if host in known:
            return known[host]
        parts = [p for p in host.split(".") if p not in ("com", "in", "org", "net", "co", "uk", "www")]
        if parts:
            return " ".join(p.capitalize() for p in parts)
    except Exception:
        pass
    return raw or "Verified Source"


def _unescape_text(value: Optional[str]) -> str:
    """Convert double-escaped literal newlines to genuine newlines and normalize spacing."""
    if not value:
        return ""
    text = value.replace("\\r\\n", "\n").replace("\\n", "\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class GenerationService:
    """Service handling prompt construction, Gemini invocation, and output validation."""

    def __init__(
        self,
        settings: Optional[GeminiSettings] = None,
        client: Optional[AIRouterClient | GeminiClient] = None,
        validator: Optional[GenerationValidator] = None,
    ):
        self.settings = settings or get_gemini_settings()
        self.client = client or AIRouterClient(self.settings)
        self.validator = validator or GenerationValidator()
        self.last_provider_used: Optional[str] = None
        self.last_model_used: Optional[str] = None

    def generate_news(
        self,
        title: str,
        content: str,
        category: str,
        source_name: Optional[str] = None,
        source_url: str = "",
        author: Optional[str] = None,
        published_at: Optional[str] = None,
        description: Optional[str] = None,
        custom_instructions: Optional[str] = None,
        subcategory: Optional[str] = None,
    ) -> GeneratedNews:
        """Transform raw source article content into validated GeneratedNews.

        Args:
            title: Headline of source article.
            content: Body text of source article.
            category: Canonical ESTD category.
            source_name: Name of publisher.
            source_url: Canonical original article URL.
            author: Author name if known.
            published_at: Publication timestamp string if known.
            description: Original summary if available.
            custom_instructions: Optional editorial focus directions.
            subcategory: Canonical ESTD subcategory if available.

        Returns:
            Fully validated GeneratedNews instance.

        Raises:
            GenerationValidationError: If generated content fails structural or grounding checks.
            GenerationException: On API or network failure.
        """
        logger.info(
            f"Building generation prompt | category='{category}' | subcategory='{subcategory}' | title='{title[:40]}...' | source='{source_name}'"
        )
        # Bound ultra-long papers/articles (>16k chars) cleanly at paragraph boundaries to fit API token limits
        bounded_content = content or ""
        if len(bounded_content) > 16000:
            cutoff = bounded_content[:16000].rfind("\n\n")
            if cutoff < 8000:
                cutoff = 16000
            bounded_content = bounded_content[:cutoff].strip()

        prompt = build_news_generation_prompt(
            title=title,
            content=bounded_content,
            category=category,
            source_name=source_name,
            source_url=source_url,
            author=author,
            published_at=published_at,
            description=description,
            custom_instructions=custom_instructions,
            subcategory=subcategory,
        )

        start_time = time.monotonic()
        generated: GeneratedNews = self.client.generate_structured(
            prompt=prompt,
            response_schema=GeneratedNews,
        )
        self.last_provider_used = getattr(self.client, "last_provider_used", None)
        self.last_model_used = getattr(self.client, "last_model_used", None)
        elapsed_ms = (time.monotonic() - start_time) * 1000
        logger.info(f"AI content generated in {elapsed_ms:.1f}ms. Validating output...")

        if not getattr(generated, "subcategory", None) and subcategory:
            generated.subcategory = subcategory

        # Normalize escaped newlines and raw URL source names before validation/persistence
        if getattr(generated, "content", None):
            generated.content = _unescape_text(generated.content)
        if getattr(generated, "summary", None):
            generated.summary = _unescape_text(generated.summary)
        if getattr(generated, "source_name", None):
            generated.source_name = clean_source_display_name(generated.source_name, source_url)
        if source_url and self.validator.validate_url(source_url.strip()):
            generated.source_url = source_url.strip()

        # Authoritatively enforce runtime UTC timestamp (prevent LLM from hallucinating training-cutoff dates)
        from datetime import datetime, timezone
        generated.generated_at = datetime.now(timezone.utc)

        # Strict validation
        self.validator.validate_generated_news(
            news=generated,
            expected_category=category,
            expected_url=source_url,
            source_content=bounded_content,
        )

        logger.info(
            f"Generated content validation passed | title='{generated.title[:40]}...' | category='{generated.category}' | subcategory='{generated.subcategory}'"
        )
        return generated

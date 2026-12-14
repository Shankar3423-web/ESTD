"""Unit tests for Step 2 ArticleExtractor, ContentExtractor, and MetadataExtractor."""
import pytest

from backend.step2_article_extraction.exceptions import (
    ContentExtractionError,
    EmptyWebpageError,
)
from backend.step2_article_extraction.extractors.article_extractor import (
    ArticleExtractor,
)


def test_extractor_valid_article(valid_article_html):
    """Rich article HTML extracts all metadata and multi-paragraph content cleanly."""
    extractor = ArticleExtractor()
    data = extractor.extract(
        valid_article_html,
        url="https://technews.example.com/articles/deepmind-breakthrough",
    )

    # Content
    assert data["content"] is not None
    assert "Google DeepMind" in data["content"]
    assert "competitive programming benchmarks" in data["content"]
    # Verify noise removal: sidebar ad and footer should NOT be in body
    assert "Advertisement" not in data["content"]
    assert "All rights reserved" not in data["content"]

    # Metadata
    assert data["title"] == "DeepMind Unveils Next-Gen AI System"
    assert data["author"] == "Dr. Alan Turing"
    assert data["published_at"] == "2026-09-29T14:30:00Z"
    assert data["canonical_url"] == "https://technews.example.com/articles/deepmind-breakthrough"
    assert data["image_url"] == "https://example.com/images/deepmind-breakthrough.jpg"
    assert data["source_name"] == "TechNews Daily"


def test_extractor_candidate_class_article(candidate_class_html):
    """Article container identified via candidate class (e.g. story-content) extracts properly."""
    extractor = ArticleExtractor()
    data = extractor.extract(
        candidate_class_html,
        url="https://quantum.example.com/milestone",
    )

    assert data["content"] is not None
    assert "fault-tolerant logical qubits" in data["content"]
    assert data["author"] == "Marie Curie"
    assert data["title"] == "Quantum Computing Milestones Reached in 2026"


def test_extractor_jsonld_body_extraction(jsonld_body_html):
    """Extraction leverages Schema.org JSON-LD articleBody when available."""
    extractor = ArticleExtractor()
    data = extractor.extract(
        jsonld_body_html,
        url="https://energy.example.com/solid-state",
    )

    assert data["content"] is not None
    assert "ceramic composite electrolyte" in data["content"].lower()
    assert data["author"] == "Prof. John Goodenough"
    assert data["published_at"] == "2026-09-28T09:15:00Z"


def test_extractor_missing_body_raises_error(missing_body_html):
    """Pages with only login forms/headers and no readable body raise ContentExtractionError."""
    extractor = ArticleExtractor()
    with pytest.raises(ContentExtractionError):
        extractor.extract(
            missing_body_html,
            url="https://paywall.example.com/report",
        )


def test_extractor_empty_html_raises_error():
    """Empty HTML string raises EmptyWebpageError."""
    extractor = ArticleExtractor()
    with pytest.raises(EmptyWebpageError):
        extractor.extract("", url="https://example.com/empty")


def test_extractor_malformed_html_handling():
    """Malformed HTML with unclosed tags is handled robustly without crashing."""
    malformed_html = """
    <html>
    <head><title>Malformed Headline</title></head>
    <body>
    <div class="article-body">
        <p>This is paragraph one describing unexpected developments in autonomous aerospace navigation.
        <p>This is paragraph two detailing the trajectory optimizations validated during atmospheric re-entry simulations.
        <span>Unclosed span without closing tag
    """
    extractor = ArticleExtractor()
    data = extractor.extract(malformed_html, url="https://aero.example.com/story")

    assert data["content"] is not None
    assert "aerospace navigation" in data["content"]
    assert "trajectory optimizations" in data["content"]


def test_extractor_preserves_article_inside_sidebar_wrapper():
    """Wrapper divs matching noise patterns (e.g. ContainerWithSidebarWrapper) must not drop <main>/<article>."""
    bbc_like_html = """
    <html>
    <head><title>BBC Sport Story</title></head>
    <body>
      <div class="ssrcss-js09yk-ContainerWithSidebarWrapper">
        <main id="main-content">
          <article>
            <p>Olympic gold medallist Elinor Barker has announced her retirement from professional cycling after a decorated career.</p>
            <p>She won four Olympic medals along with seven world championship titles over more than a decade on the track.</p>
          </article>
        </main>
        <div class="sidebar-promo"><p>Related promo sidebar text that should be stripped.</p></div>
      </div>
    </body>
    </html>
    """
    extractor = ArticleExtractor()
    data = extractor.extract(bbc_like_html, url="https://www.bbc.co.uk/sport/olympics/articles/test")
    assert "Elinor Barker" in data["content"]
    assert "four Olympic medals" in data["content"]
    assert "Related promo sidebar" not in data["content"]


def test_extractor_rejects_truncated_jsonld_teaser():
    """Truncated JSON-LD articleBody ending in [&hellip;] must not override full HTML <article> content."""
    variety_like_html = """
    <html>
    <head>
      <title>Sample Film News</title>
      <script type="application/ld+json">
        {"@type": "NewsArticle", "headline": "Sample Film News", "articleBody": "Short teaser intro explaining what happened on set [&amp;hellip;]"}
      </script>
    </head>
    <body>
      <article>
        <p>First full paragraph detailing the production schedule and creative process in comprehensive detail.</p>
        <p>Second full paragraph explaining cast reactions, release dates, and theatrical distribution plans worldwide.</p>
      </article>
    </body>
    </html>
    """
    extractor = ArticleExtractor()
    data = extractor.extract(variety_like_html, url="https://variety.example.com/film/test")
    assert "Second full paragraph" in data["content"]
    assert "[&hellip;]" not in data["content"]


def test_extractor_preserves_blogger_widget_and_ad_prefixed_article_body():
    """Containers like widget Blog or ecom-ad-content io-article-body must not be stripped as noise."""
    hackernews_like_html = """
    <html>
    <head><title>Security Breach Report</title></head>
    <body>
      <article><p>Promo card text only.</p></article>
      <div class="widget Blog" id="Blog1">
        <div class="articlebody" id="articlebody">
          <p>Security researchers uncovered an LLM-assisted intrusion targeting identity servers across multiple sectors.</p>
          <p>Analysts documented credential harvesting, lateral movement, and remediation guidance for defenders.</p>
        </div>
      </div>
    </body>
    </html>
    """
    extractor = ArticleExtractor()
    data = extractor.extract(hackernews_like_html, url="https://thehackernews.example.com/post")
    assert "LLM-assisted intrusion" in data["content"]
    assert "remediation guidance" in data["content"]

    oneindia_like_html = """
    <html>
    <head><title>Entertainment Update</title></head>
    <body>
      <article>
        <div class="ecom-ad-content io-article-body">
          <h2>Key Turning Point</h2>
          <p>Contestants faced an unexpected twist during the finale race as alliances shifted inside the house.</p>
          <p>Viewers reacted strongly online ahead of the weekend elimination episode.</p>
        </div>
      </article>
    </body>
    </html>
    """
    data2 = extractor.extract(oneindia_like_html, url="https://hindi.oneindia.example.com/post")
    assert "### Key Turning Point" in data2["content"]
    assert "unexpected twist" in data2["content"]
    assert "weekend elimination" in data2["content"]

"""Content extractor for identifying and extracting the core article body from HTML."""
import html as html_lib
import re
from typing import Any, Dict, List, Optional
from bs4 import BeautifulSoup, Tag

from backend.step2_article_extraction.exceptions.extraction_exceptions import (
    ContentExtractionError,
)

# Common noise element selectors to strip before evaluating text bodies
NOISE_TAGS = [
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "button",
    "iframe",
    "svg",
    "canvas",
]

# Patterns in class or id indicating non-article noise (word/delimiter bounded)
NOISE_CLASSES_PATTERN = re.compile(
    r"(?:^|[\s_-])(comments?|sidebar|advert(?:isement)?|ads?|promo|newsletter|cookie|popup|social|share|widget|menu|nav(?:igation)?|related[-_]?(?:posts?|articles?|stories|topics?|news)|storyline|tag[-_]?list)(?:$|[\s_-])",
    re.IGNORECASE,
)

# Patterns in class or id indicating potential article body containers
ARTICLE_CANDIDATE_PATTERN = re.compile(
    r"(article[-_]?body|articlebody|story[-_]?body|storybody|story[-_]?content|entry[-_]?content|"
    r"post[-_]?content|article[-_]?content|main[-_]?content|article__body|article__content|"
    r"rich[-_]?text|post[-_]?body|postbody|oi-article-lt|oi-story-wrapper|io-article-body)",
    re.IGNORECASE,
)

# Detect truncated JSON-LD snippets such as Variety's "[&hellip;]"
TRUNCATED_BODY_PATTERN = re.compile(
    r"(\[\s*(?:&hellip;|\.\.\.|…)\s*\]|\[\+\d+\s*chars\]|\.{3}\s*$|…\s*$)",
    re.IGNORECASE,
)


class ContentExtractor:
    """Extracts the main readable body text from an HTML document using structured and heuristic strategies."""

    def __init__(self, min_length: int = 80, min_words: int = 15):
        self.min_length = min_length
        self.min_words = min_words

    def extract(
        self,
        soup: BeautifulSoup,
        json_ld: Optional[Dict[str, Any]] = None,
        url: str = "",
    ) -> str:
        """Extract the main article body text.

        Prefers structured HTML extraction (preserving paragraphs & headings) over JSON-LD
        whenever HTML yields comparable or richer content, and rejects truncated JSON-LD teasers.
        """
        ld_body = ""
        ld_is_truncated = False
        if json_ld and json_ld.get("articleBody"):
            ld_body = html_lib.unescape(str(json_ld["articleBody"])).strip()
            ld_is_truncated = bool(TRUNCATED_BODY_PATTERN.search(ld_body))

        # Parse clean soup to safely strip noise without mutating metadata soup
        clean_soup = BeautifulSoup(str(soup), "html.parser")
        self._strip_noise(clean_soup)

        html_body = self._extract_best_html_body(clean_soup)

        # Prefer structured HTML body if valid and not vastly shorter than non-truncated JSON-LD
        if html_body and self._is_valid_body(html_body):
            if (
                not ld_body
                or ld_is_truncated
                or len(html_body) >= len(ld_body) * 0.65
                or ("\n\n" in html_body and "\n\n" not in ld_body and len(html_body) >= len(ld_body) * 0.50)
            ):
                return html_body

        # Fallback to JSON-LD articleBody only if valid and not a truncated teaser
        if ld_body and not ld_is_truncated and self._is_valid_body(ld_body):
            return ld_body

        # Last resort: return whichever non-empty valid body we have
        if html_body and self._is_valid_body(html_body):
            return html_body
        if ld_body and self._is_valid_body(ld_body):
            return ld_body

        raise ContentExtractionError(
            url=url,
            reason="No readable article content or sustained paragraphs found in webpage.",
        )

    def _extract_best_html_body(self, clean_soup: BeautifulSoup) -> str:
        """Evaluate semantic containers, candidate divs, and paragraph clusters to find the fullest article body."""
        # Strategy A: Candidate containers with explicit article class/id (often more precise than <article> promos)
        candidates = clean_soup.find_all(
            ["div", "section", "article"],
            attrs={"class": ARTICLE_CANDIDATE_PATTERN},
        ) + clean_soup.find_all(
            ["div", "section", "article"],
            attrs={"id": ARTICLE_CANDIDATE_PATTERN},
        )
        if candidates:
            best_candidate = self._score_candidates(candidates)
            if best_candidate:
                body = self._extract_paragraphs_from_container(best_candidate)
                if self._is_valid_body(body):
                    return body

        # Strategy B: Score ALL <article> elements (avoid returning a short promo <article> card)
        article_tags = clean_soup.find_all("article")
        if article_tags:
            best_article = self._score_candidates(article_tags)
            if best_article:
                body = self._extract_paragraphs_from_container(best_article)
                if self._is_valid_body(body):
                    return body

        # Strategy C: Semantic <main> or [role="main"]
        main_tags = clean_soup.find_all("main") + clean_soup.find_all(attrs={"role": "main"})
        if main_tags:
            best_main = self._score_candidates(main_tags)
            if best_main:
                body = self._extract_paragraphs_from_container(best_main)
                if self._is_valid_body(body):
                    return body

        # Strategy D: Paragraph clustering fallback across remaining body
        body_tag = clean_soup.find("body") or clean_soup
        paragraphs = body_tag.find_all("p")
        if paragraphs:
            valid_p_texts = []
            for p in paragraphs:
                raw_text = p.get_text(" ", strip=True)
                p_text = re.sub(r"\s+", " ", raw_text).strip()
                p_text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", p_text)
                if len(p_text.split()) >= 6:
                    valid_p_texts.append(p_text)

            combined_text = "\n\n".join(valid_p_texts)
            if self._is_valid_body(combined_text):
                return combined_text

        return ""

    def _strip_noise(self, soup: BeautifulSoup) -> None:
        """Remove boilerplate elements, scripts, ads, and navigation from the soup."""
        for tag_name in NOISE_TAGS:
            for el in soup.find_all(tag_name):
                el.decompose()

        # Remove elements with noise classes/ids while strictly protecting article containers and wrappers
        for el in list(soup.find_all(True)):
            if el.parent is None or not getattr(el, "attrs", None):
                continue
            classes = el.get("class") or []
            class_str = " ".join(classes) if isinstance(classes, list) else str(classes)
            id_str = str(el.get("id") or "")

            # Never remove an element that is itself an article candidate
            if ARTICLE_CANDIDATE_PATTERN.search(class_str) or ARTICLE_CANDIDATE_PATTERN.search(id_str):
                continue

            if NOISE_CLASSES_PATTERN.search(class_str) or NOISE_CLASSES_PATTERN.search(id_str):
                # Never delete the article/main container itself or any wrapper containing it or candidate containers
                if (
                    el.name in ["article", "main", "body", "html"]
                    or el.get("role") == "main"
                    or el.find(["article", "main"]) is not None
                    or el.find(attrs={"role": "main"}) is not None
                    or el.find(["div", "section", "article"], class_=ARTICLE_CANDIDATE_PATTERN) is not None
                    or el.find(["div", "section", "article"], id=ARTICLE_CANDIDATE_PATTERN) is not None
                ):
                    continue
                el.decompose()

    def _extract_paragraphs_from_container(self, container: Tag) -> str:
        """Extract clean paragraphs and subheadings from a container in document order."""
        blocks = container.find_all(["p", "h2", "h3", "h4", "li"])
        items: List[tuple[str, str]] = []
        seen_texts = set()

        for el in blocks:
            # Skip nested blocks already processed via parent <p> or <li>
            if el.name == "li" and el.find_parent("p"):
                continue
            if el.name in ("h2", "h3", "h4") and el.find_parent("p"):
                continue

            raw_text = el.get_text(" ", strip=True)
            text = re.sub(r"\s+", " ", raw_text).strip()
            text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
            text = re.sub(r"([(\[])\s+", r"\1", text)
            text = re.sub(r"([“‘])\s+", r"\1", text)
            text = re.sub(r"\s+([”’])", r"\1", text)
            if not text:
                continue

            links = el.find_all("a")
            link_len = sum(len(a.get_text(strip=True)) for a in links)
            link_ratio = (link_len / len(text)) if len(text) > 0 else 0.0

            # Skip navigation-style link-heavy <li> items
            if el.name == "li":
                if len(text) < 25 or link_ratio > 0.65:
                    continue

            if el.name in ("h2", "h3", "h4"):
                # Skip related-story link headings or tag-cloud headings
                if link_ratio > 0.65 or len(text) < 4 or len(text) > 140:
                    continue
                if text not in seen_texts:
                    seen_texts.add(text)
                    items.append(("h", f"### {text}"))
            elif len(text) > 15 and text not in seen_texts:
                seen_texts.add(text)
                items.append(("p", text))

        # Drop trailing orphan headings that have no body paragraph following them
        while items and items[-1][0] == "h":
            items.pop()

        if items:
            return "\n\n".join(text for _, text in items)

        # Fallback to direct container text if no <p> tags
        direct_text = container.get_text(separator="\n\n", strip=True)
        return direct_text

    def _score_candidates(self, candidates: List[Tag]) -> Optional[Tag]:
        """Score candidate containers based on paragraph count and text length."""
        best_tag: Optional[Tag] = None
        best_score = -1.0

        for candidate in candidates:
            paragraphs = candidate.find_all("p")
            p_text_len = sum(len(p.get_text(" ", strip=True)) for p in paragraphs)
            text = candidate.get_text(" ", strip=True)
            text_len = len(text)

            # Link density penalty
            links = candidate.find_all("a")
            link_text_len = sum(len(a.get_text(strip=True)) for a in links)
            link_density = (link_text_len / text_len) if text_len > 0 else 1.0

            # Ignore navigation menus or link-stuffed boxes
            if link_density > 0.5:
                continue

            # Prefer containers rich in actual <p> prose over link-list wrappers
            score = len(paragraphs) * 50 + p_text_len * 0.25 + text_len * 0.05
            if score > best_score:
                best_score = score
                best_tag = candidate

        return best_tag

    def _is_valid_body(self, text: str) -> bool:
        """Check if extracted body meets minimal length and word requirements."""
        if not text:
            return False
        clean = text.strip()
        return len(clean) >= self.min_length and len(clean.split()) >= self.min_words

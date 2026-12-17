"""Centralized prompt templates for Step 7 Gemini AI Content Generation."""
from typing import Optional


def build_news_generation_prompt(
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
) -> str:
    """Build a comprehensive, strictly factual generation prompt for Gemini.

    Ensures zero-hallucination, strict source grounding, correct category adherence,
    and structured output compliance.
    """
    source_name_str = source_name.strip() if source_name else "Trusted Source"
    author_str = f"Author: {author}\n" if author else ""
    pub_str = f"Published Date: {published_at}\n" if published_at else ""
    desc_str = f"Original Summary: {description}\n" if description else ""
    from backend.common.constants.categories import CATEGORY_SUBCATEGORIES_MAP
    canonical_subs = CATEGORY_SUBCATEGORIES_MAP.get(category, ())
    subcat_options = ", ".join(f'"{s}"' for s in canonical_subs) if canonical_subs else ""
    subcat_guidance = (
        f"Allowed Canonical Subcategories for {category}: [{subcat_options}]\n"
        if subcat_options else ""
    )
    subcat_str = f"Target Subcategory: {subcategory}\n" if subcategory else ""
    custom_inst_str = (
        f"\nEDITORIAL GUIDANCE:\n{custom_instructions}\n" if custom_instructions else ""
    )

    prompt = f"""You are the lead editor and senior investigative journalist for the ESTD News Intelligence Engine.
Your mission is to transform the provided raw knowledge-source article into a COMPLETE, PUBLICATION-QUALITY ESTD NEWS ARTICLE.

YOU ARE GENERATING A COMPLETE ESTD PUBLICATION ARTICLE, NOT A SUMMARY, ABSTRACT, OR BRIEF NOTE.

================================================================================
CRITICAL FACTUAL SAFETY & GROUNDING RULES (ZERO HALLUCINATION):
================================================================================
1. STRICT SOURCE GROUNDING:
   - Use ONLY facts, statements, entities, numbers, percentages, dates, and conclusions present in the SOURCE ARTICLE below.
   - You may reorganize, synthesize, structure, and provide explanatory analysis of the provided information.
   - Explain real-world implications that are reasonably supported by the available source material.
2. ABSOLUTELY NO INVENTIONS (NON-NEGOTIABLE):
   - DO NOT invent people, organizations, spokespersons, or institutions.
   - DO NOT fabricate statistics, percentages, metrics, or financial figures.
   - DO NOT fabricate quotations, comments, or interview statements.
   - DO NOT fabricate dates, locations, regulatory actions, or historical occurrences.
   - DO NOT invent technical specifications or product features not stated in the source.
   - If the source does not mention a detail, DO NOT invent it.
3. NO GENERIC PADDING OR VERBATIM REPETITION:
   - DO NOT use generic AI filler, fluff, or boilerplate phrasing.
   - DO NOT repeat the executive summary verbatim inside the article body.
   - DO NOT repeat identical paragraphs across sections.
4. CATEGORY & SUBCATEGORY FIDELITY:
   - The output category MUST be EXACTLY: "{category}". Do NOT alter or substitute it.
   - The output subcategory MUST be strictly selected from the allowed subcategories for this category: [{subcat_options}].
5. SOURCE ATTRIBUTION:
   - Set source_name to: "{source_name_str}"
   - Set source_url to: "{source_url}"

6. LANGUAGE & FORMATTING INTEGRITY:
   - Always write the output (title, subtitle, summary, content, tldr, key_quote, takeaways, topics) in clear, crisp English—even if the source article is in Telugu, Hindi, or another language. Translate all names, scores, dates, and facts accurately.
   - Use genuine newline breaks inside JSON strings (not double-escaped literal \\n sequences).
   - Use clean Markdown level-3 headings (`### Section Title`) for subsections inside `content`.

================================================================================
REQUIRED ESTD PUBLICATION ARTICLE STRUCTURE & QUALITY STANDARDS:
================================================================================
1. TITLE:
   - Strong, factual, high-impact English headline (5-300 characters) capturing the core news event.
2. SUBTITLE:
   - Informative secondary deck (up to 400 characters) providing essential context.
3. EXECUTIVE SUMMARY:
   - A substantive 2-3 paragraph executive brief (minimum 50 characters) summarizing the core development, key players/figures, and primary significance.
4. ARTICLE BODY (CONTENT):
   - COMPLETE, IN-DEPTH PUBLICATION ARTICLE preserving ALL specific facts, scores, statistics, names, dates, quotes, and sequences from the source.
   - Do NOT drop match details, named individuals, financial figures, methodology details, or sub-events present in the source.
   - Target approximately 600 to 1,500 words whenever full source material is available.
   - Even when source text is concise, unpack every confirmed detail, background mechanism, named citation, and practical implication across well-developed paragraphs without padding with negative meta-statements (NEVER write "The source does not provide...", "cannot be confirmed from the report", or "no further details were given").
   - Focus strictly on what IS known and documented in the source rather than writing sections about what is missing.
   - Structure the article logically using `### Section Heading` headings tailored directly to the story:
     * Sports: Match Overview / First Innings or Opening Phase / Turning Point / Decisive Phase or Chase / Key Player Performances
     * Tech: What Was Announced / Technical & Product Details / Market & Competitive Context / Deployment & Outlook
     * Business & Finance: Key Announcement & Figures / Market Drivers & Strategy / Financial & Regulatory Impact / Outlook
     * Entertainment: Core Development / Cast, Production & Release Details / Audience & Industry Context
     * Developments: What Happened / Policy, Civic & Ground Details / Stakeholder Responses / What Happens Next
   - Write with the authoritative, crystal-clear tone of a premier global publication.
5. TLDR (30-SECOND BRIEFING — `tldr` array of 3 objects `{{icon, title, text}}`):
   - Provide 3 distinct, ultra-specific briefing capsules grounded ONLY in the article's concrete facts (numbers, names, outcomes—NO generic filler like "key milestones have been established").
6. KEY QUOTE (`key_quote` & `key_quote_author`):
   - Provide a verbatim quote from a person/statement in the source article (with `key_quote_author` set to the speaker), OR if no direct quote exists in the source, provide the single most impactful factual highlight sentence from the article (attributed to "{source_name_str}").
7. TAKEAWAYS (`takeaways` array of 3 strings):
   - Provide 3 concrete, story-specific bottom-line takeaways citing real facts, metrics, or consequences from this article.
8. TOPICS (`topics` array of 3-6 strings):
   - Provide 3-6 specific named entities, people, teams, companies, locations, or tournaments from the article (e.g., "Baroda", "Rasikh Salam Dar", "Syed Mushtaq Ali Trophy 2026").

================================================================================
SOURCE ARTICLE DETAILS:
================================================================================
Target Category: {category}
{subcat_guidance}{subcat_str}Original Title: {title}
{desc_str}{author_str}{pub_str}Publisher: {source_name_str}
Source URL: {source_url}

ARTICLE BODY:
{content}
================================================================================{custom_inst_str}
Generate the complete publication output matching the requested JSON schema accurately.
"""
    return prompt

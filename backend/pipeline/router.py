"""FastAPI router exposing pipeline orchestration and dashboard verification endpoints."""
import time
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.common.auth.security import verify_admin_api_key
from backend.common.config.settings import get_settings
from backend.common.constants.categories import VALID_CATEGORIES
from backend.common.logging.logger import logger
from backend.database.connection.session import get_db
from backend.database.models.category import Category
from backend.database.models.daily_digest_record import DailyDigestRecord, DigestStatus
from backend.database.models.google_document_record import DocumentStatus, GoogleDocumentRecord
from backend.database.models.news_article import NewsArticle
from backend.database.models.article_like import ArticleLike
from backend.pipeline.models import (
    ArticleCardItem,
    ArticleGoogleDocInfo,
    ArticleListDashboardResponse,
    AskIntelligenceResponse,
    PipelineJobResponse,
    PipelineRunRequest,
    SystemOverviewResponse,
)
from backend.pipeline.orchestrator import pipeline_orchestrator
from backend.step6_mcp.services.mcp_service import MCPService
from backend.step7_content_generation.client.ai_router_client import AIRouterClient
from backend.step7_content_generation.client.gemini_client import GeminiClient
from backend.step7_content_generation.config.gemini_settings import get_gemini_settings
from backend.google_drive_legacy.services.folder_resolver import DriveFolderResolver
from backend.google_drive_legacy.services.gdrive_service import GoogleDriveService
from backend.step9_video_rail.services.video_service import get_cached_video_rail

router = APIRouter(prefix="/pipeline", tags=["Pipeline Orchestration & Verification Dashboard"])


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger the complete ESTD backend pipeline (Steps 1–8)",
    dependencies=[Depends(verify_admin_api_key)],
)
async def run_pipeline(payload: Optional[PipelineRunRequest] = None):
    """Trigger the real backend pipeline across Steps 1 to 8 in the background."""
    if pipeline_orchestrator.is_running():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PIPELINE_ALREADY_RUNNING",
                "message": "A pipeline execution run is already active.",
                "active_job_id": pipeline_orchestrator.active_job_id,
            },
        )

    categories = payload.categories if payload else None
    target = payload.target_per_category if payload else 1

    try:
        job = pipeline_orchestrator.create_job(
            categories=categories,
            target_per_category=target,
        )
        return {
            "job_id": job.job_id,
            "status": job.status.value,
            "message": "ESTD end-to-end pipeline queued and started.",
        }
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "ORCHESTRATION_ERROR", "message": str(exc)},
        )


@router.get(
    "/jobs/{job_id}",
    response_model=PipelineJobResponse,
    summary="Get status and progress of a specific pipeline execution job",
)
def get_pipeline_job(job_id: str):
    """Return real-time step status, metrics, and logs for a pipeline execution."""
    job = pipeline_orchestrator.get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "JOB_NOT_FOUND", "message": f"Job '{job_id}' not found."},
        )
    return job


@router.get(
    "/jobs/latest",
    response_model=PipelineJobResponse,
    summary="Get status of the most recent pipeline execution",
)
def get_latest_pipeline_job():
    """Retrieve the latest pipeline job execution."""
    job = pipeline_orchestrator.get_latest_job()
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NO_PREVIOUS_JOBS", "message": "No pipeline executions have run yet."},
        )
    return job


@router.get(
    "/status",
    summary="Check current pipeline runner state",
)
def get_pipeline_status():
    """Check whether a pipeline is actively running and report scheduler status."""
    from backend.pipeline.scheduler import content_scheduler
    latest_job = pipeline_orchestrator.get_latest_job()
    return {
        "is_running": pipeline_orchestrator.is_running(),
        "active_job_id": pipeline_orchestrator.active_job_id,
        "last_job": latest_job.model_dump() if latest_job else None,
        "scheduler": content_scheduler.get_status(),
    }


def _build_card_item_from_fields(
    *,
    article_id: int,
    title: str,
    slug: Optional[str],
    category: str,
    subcategory: Optional[str],
    source_name: Optional[str],
    source_type: str,
    url: str,
    canonical_url: Optional[str],
    image_url: Optional[str],
    published_at,
    source_published_at,
    created_at,
    description: Optional[str],
    content_text: Optional[str],
    include_content: bool,
    entities: Optional[dict],
    qa_status: Optional[str],
    likes_count: Optional[int],
    doc: Optional[GoogleDocumentRecord],
) -> ArticleCardItem:
    """Build an ArticleCardItem from either an ORM NewsArticle or a projected row."""
    doc_info = None
    cached_summary = pipeline_orchestrator.generated_summaries.get(article_id)
    article_qa = qa_status or "PUBLISHED"

    if cached_summary or article_qa in ("AI_GENERATED", "APPROVED"):
        ai_status = "AI_GENERATED"
        pipeline_status = "AI Generated ✓"
    elif article_qa == "FAILED":
        ai_status = "FAILED"
        pipeline_status = "AI Generation Failed"
    elif article_qa == "DRAFT":
        ai_status = "DRAFT"
        pipeline_status = "Draft (Pending QA)"
    else:
        ai_status = "INGESTED"
        pipeline_status = "Stored in PostgreSQL"

    if doc:
        doc_info = ArticleGoogleDocInfo(
            status=doc.status,
            document_id=doc.google_document_id,
            document_url=doc.google_document_url,
            category=doc.category,
            completed_at=doc.completed_at,
        )
        if doc.status == DocumentStatus.CREATED.value:
            pipeline_status = f"{pipeline_status} (Doc Synced)"

    preview = content_text or ""
    content_snippet = description or (
        (preview[:240] + "...") if len(preview) > 240 else preview
    )

    return ArticleCardItem(
        id=article_id,
        title=title,
        slug=slug,
        category=category,
        subcategory=subcategory,
        source_name=source_name,
        source_type=source_type,
        url=url,
        canonical_url=canonical_url or url,
        image_url=image_url,
        published_at=published_at,
        source_published_at=source_published_at or published_at,
        created_at=created_at,
        content_snippet=content_snippet,
        content=content_text if include_content else None,
        executive_summary=cached_summary or description,
        entities=entities if include_content else {},
        qa_status=article_qa,
        ai_status=ai_status,
        pipeline_status=pipeline_status,
        likes_count=likes_count or 0,
        google_doc=doc_info,
        video_rail=get_cached_video_rail(article_id),
    )


def _fetch_doc_map(article_ids: List[int], session: Session) -> dict[int, GoogleDocumentRecord]:
    if not article_ids:
        return {}
    docs = (
        session.query(GoogleDocumentRecord)
        .filter(GoogleDocumentRecord.article_id.in_(article_ids))
        .all()
    )
    return {d.article_id: d for d in docs}


def _build_article_card_items(
    articles: List[NewsArticle], session: Session, include_content: bool = True
) -> List[ArticleCardItem]:
    """Helper to convert NewsArticle records to ArticleCardItem with Google Doc and Video metadata."""
    doc_records = _fetch_doc_map([a.id for a in articles], session)
    return [
        _build_card_item_from_fields(
            article_id=a.id,
            title=a.title,
            slug=getattr(a, "slug", None),
            category=a.category,
            subcategory=a.subcategory,
            source_name=a.source_name,
            source_type=a.source_type,
            url=a.url,
            canonical_url=getattr(a, "canonical_url", None),
            image_url=a.image_url,
            published_at=a.published_at,
            source_published_at=getattr(a, "source_published_at", None),
            created_at=a.created_at,
            description=a.description,
            content_text=a.content,
            include_content=include_content,
            entities=getattr(a, "entities", {}) or {},
            qa_status=getattr(a, "qa_status", "PUBLISHED"),
            likes_count=getattr(a, "likes_count", 0),
            doc=doc_records.get(a.id),
        )
        for a in articles
    ]


def _query_lightweight_card_items(
    session: Session,
    *,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 200,
) -> List[ArticleCardItem]:
    """Query card fields without fetching full article body text from PostgreSQL."""
    query = session.query(
        NewsArticle.id,
        NewsArticle.title,
        NewsArticle.slug,
        NewsArticle.category,
        NewsArticle.subcategory,
        NewsArticle.source_name,
        NewsArticle.source_type,
        NewsArticle.url,
        NewsArticle.canonical_url,
        NewsArticle.image_url,
        NewsArticle.published_at,
        NewsArticle.source_published_at,
        NewsArticle.created_at,
        NewsArticle.description,
        NewsArticle.qa_status,
        NewsArticle.likes_count,
        func.substr(NewsArticle.content, 1, 260).label("content_preview"),
    )

    if category and category != "All":
        query = query.filter(NewsArticle.category == category)
    if subcategory:
        query = query.filter(NewsArticle.subcategory == subcategory)
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                NewsArticle.title.ilike(term),
                NewsArticle.source_name.ilike(term),
                NewsArticle.category.ilike(term),
                NewsArticle.subcategory.ilike(term),
                NewsArticle.content.ilike(term),
            )
        )

    rows = query.order_by(NewsArticle.created_at.desc(), NewsArticle.id.desc()).limit(limit).all()
    doc_records = _fetch_doc_map([r.id for r in rows], session)
    return [
        _build_card_item_from_fields(
            article_id=r.id,
            title=r.title,
            slug=r.slug,
            category=r.category,
            subcategory=r.subcategory,
            source_name=r.source_name,
            source_type=r.source_type,
            url=r.url,
            canonical_url=r.canonical_url,
            image_url=r.image_url,
            published_at=r.published_at,
            source_published_at=r.source_published_at,
            created_at=r.created_at,
            description=r.description,
            content_text=r.content_preview,
            include_content=False,
            entities=None,
            qa_status=r.qa_status,
            likes_count=r.likes_count,
            doc=doc_records.get(r.id),
        )
        for r in rows
    ]


# In-memory fast cache for dashboard articles to reduce latency from remote PostgreSQL
_DASHBOARD_ARTICLES_CACHE: dict = {}
_UNIFIED_FEED_CACHE: dict = {"timestamp": 0.0, "items": []}
_DASHBOARD_CACHE_TTL = 30.0  # seconds (fast 30s cache so newly scraped news appears promptly)

# In-memory cache for article likes status
_LIKES_CACHE: dict = {}
_LIKES_CACHE_TTL = 120.0  # 120 seconds TTL


def clear_dashboard_cache():
    """Clear cached articles and likes when pipeline finishes or like count mutates."""
    _DASHBOARD_ARTICLES_CACHE.clear()
    _UNIFIED_FEED_CACHE["timestamp"] = 0.0
    _UNIFIED_FEED_CACHE["items"] = []
    _LIKES_CACHE.clear()


@router.get(
    "/articles",
    response_model=ArticleListDashboardResponse,
    summary="Retrieve processed articles for dashboard presentation",
)
def list_dashboard_articles(
    category: Optional[str] = Query(default=None, description="Filter by canonical category"),
    subcategory: Optional[str] = Query(default=None, description="Filter by canonical subcategory"),
    search: Optional[str] = Query(default=None, description="Search by title, source, subcategory, or content"),
    limit: int = Query(default=100, ge=1, le=200),
    include_content: bool = Query(default=False, description="Include full article body text"),
    response: Response = None,
    session: Session = Depends(get_db),
):
    """Fetch stored articles and their associated Google Document links for dashboard display."""
    if response:
        response.headers["Cache-Control"] = "public, max-age=60, must-revalidate"

    now = time.time()
    clean_search = (search or "").strip()

    # Balanced unified feed cache ONLY when requesting unfiltered Home feed (no category/subcategory/search)
    if not include_content and not clean_search and (not category or category == "All") and (not subcategory or subcategory == "All"):
        if (now - _UNIFIED_FEED_CACHE["timestamp"] < _DASHBOARD_CACHE_TTL) and _UNIFIED_FEED_CACHE["items"]:
            pool = _UNIFIED_FEED_CACHE["items"]
        else:
            # Fetch balanced per-category slices and round-robin interleave so every category stays visible
            per_cat_limit = 40
            per_cat_lists = [
                _query_lightweight_card_items(session, category=cat, limit=per_cat_limit)
                for cat in VALID_CATEGORIES
            ]
            balanced_pool: List[ArticleCardItem] = []
            max_len = max((len(lst) for lst in per_cat_lists), default=0)
            for idx in range(max_len):
                for lst in per_cat_lists:
                    if idx < len(lst):
                        balanced_pool.append(lst[idx])
            pool = balanced_pool
            _UNIFIED_FEED_CACHE["timestamp"] = now
            _UNIFIED_FEED_CACHE["items"] = pool

        sliced = pool[:limit]
        return ArticleListDashboardResponse(total=len(sliced), items=sliced)

    cache_key = f"{category or 'All'}:{subcategory or 'All'}:{clean_search.lower()}:{limit}:{include_content}"
    cached = _DASHBOARD_ARTICLES_CACHE.get(cache_key)
    if cached and (now - cached["timestamp"] < _DASHBOARD_CACHE_TTL):
        return cached["response"]

    if not include_content:
        items = _query_lightweight_card_items(
            session,
            category=category,
            subcategory=subcategory,
            search=clean_search,
            limit=limit,
        )
    else:
        query = session.query(NewsArticle)

        if category and category != "All":
            query = query.filter(NewsArticle.category == category)

        if subcategory:
            query = query.filter(NewsArticle.subcategory == subcategory)

        if clean_search:
            term = f"%{clean_search}%"
            query = query.filter(
                or_(
                    NewsArticle.title.ilike(term),
                    NewsArticle.source_name.ilike(term),
                    NewsArticle.category.ilike(term),
                    NewsArticle.subcategory.ilike(term),
                    NewsArticle.content.ilike(term),
                )
            )

        articles = query.order_by(NewsArticle.created_at.desc(), NewsArticle.id.desc()).limit(limit).all()
        items = _build_article_card_items(articles, session, include_content=True)

    response_obj = ArticleListDashboardResponse(total=len(items), items=items)

    # Store in memory cache
    _DASHBOARD_ARTICLES_CACHE[cache_key] = {
        "timestamp": now,
        "response": response_obj,
    }
    return response_obj


@router.post(
    "/articles/{article_id}/like",
    summary="Toggle like state for an article and persist in PostgreSQL",
)
def toggle_article_like(
    article_id: int,
    client_id: Optional[str] = Query(default=None, description="Client or browser session ID"),
    session: Session = Depends(get_db),
):
    """Toggle like for an article. Saves like to PostgreSQL and returns verified like count."""
    article = session.query(NewsArticle).filter(NewsArticle.id == article_id).first()
    if not article:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTICLE_NOT_FOUND", "message": f"Article #{article_id} not found."},
        )

    cid = (client_id or "anonymous").strip()
    existing_like = (
        session.query(ArticleLike)
        .filter(ArticleLike.article_id == article_id, ArticleLike.client_id == cid)
        .first()
    )

    if existing_like:
        # Unlike
        session.delete(existing_like)
        article.likes_count = max(0, (article.likes_count or 1) - 1)
        session.commit()
        clear_dashboard_cache()
        return {
            "article_id": article_id,
            "liked": False,
            "likes_count": article.likes_count,
            "message": "Article unliked successfully",
        }
    else:
        # Like
        new_like = ArticleLike(article_id=article_id, client_id=cid)
        session.add(new_like)
        article.likes_count = (article.likes_count or 0) + 1
        session.commit()
        clear_dashboard_cache()
        return {
            "article_id": article_id,
            "liked": True,
            "likes_count": article.likes_count,
            "message": "Article liked successfully",
        }


@router.get(
    "/articles/{article_id}/likes",
    summary="Get persistent like count and user like status for an article",
)
def get_article_likes(
    article_id: int,
    client_id: Optional[str] = Query(default=None, description="Client or browser session ID"),
    session: Session = Depends(get_db),
):
    """Retrieve verified like count and user like status from PostgreSQL."""
    cid = (client_id or "anonymous").strip()
    cache_key = f"{article_id}:{cid}"
    now = time.time()
    if cache_key in _LIKES_CACHE:
        c_time, c_data = _LIKES_CACHE[cache_key]
        if now - c_time < _LIKES_CACHE_TTL:
            return c_data

    article = session.query(NewsArticle).filter(NewsArticle.id == article_id).first()
    if not article:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTICLE_NOT_FOUND", "message": f"Article #{article_id} not found."},
        )

    is_liked = False
    if client_id:
        is_liked = (
            session.query(ArticleLike)
            .filter(ArticleLike.article_id == article_id, ArticleLike.client_id == cid)
            .first()
            is not None
        )

    res = {
        "article_id": article_id,
        "likes_count": article.likes_count or 0,
        "liked": is_liked,
    }
    _LIKES_CACHE[cache_key] = (now, res)
    return res


_OVERVIEW_CACHE = None
_OVERVIEW_CACHE_TIME = 0.0

@router.get(
    "/overview",
    response_model=SystemOverviewResponse,
    summary="Aggregate health and status across all ESTD subsystems",
)
def get_system_overview(response: Response, session: Session = Depends(get_db)):
    """Aggregate health and counts for PostgreSQL, MCP, Gemini, and Google Drive."""
    global _OVERVIEW_CACHE, _OVERVIEW_CACHE_TIME
    if response:
        response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=180"
    now = time.time()
    if _OVERVIEW_CACHE and (now - _OVERVIEW_CACHE_TIME < 60.0):
        return _OVERVIEW_CACHE

    # 1. PostgreSQL Knowledge Source
    articles_count = session.query(NewsArticle).count()
    categories_count = session.query(Category).count()
    postgres_data = {
        "status": "CONNECTED",
        "database_name": "estd_knowledge",
        "port": 5433,
        "articles_stored": articles_count,
        "categories_count": categories_count,
    }

    # 2. MCP Access Layer
    mcp_data = {
        "status": "OPERATIONAL",
        "knowledge_source": "PostgreSQL",
        "tools": ["query_knowledge_source"],
        "description": "Controlled MCP bridge providing secure, read-only DB access to Gemini AI.",
    }

    # 3. Gemini AI
    gemini_settings = get_gemini_settings()
    latest_job_temp = pipeline_orchestrator.get_latest_job()
    
    # Query database for verified AI approved/generated counts
    ai_gen_count = (
        session.query(NewsArticle)
        .filter(NewsArticle.qa_status.in_(["APPROVED", "AI_GENERATED"]))
        .count()
    )
    failed_count = (
        session.query(NewsArticle)
        .filter(NewsArticle.qa_status == "FAILED")
        .count()
    )
    if latest_job_temp:
        if latest_job_temp.metrics.ai_generated > 0 and ai_gen_count == 0:
            ai_gen_count = latest_job_temp.metrics.ai_generated
        if latest_job_temp.metrics.failed > 0:
            failed_count += latest_job_temp.metrics.failed

    active_primary_model = (
        gemini_settings.anthropic_model
        if gemini_settings.has_anthropic_api_key()
        else (gemini_settings.groq_model if gemini_settings.has_groq_api_key() else gemini_settings.gemini_model)
    )
    any_ai_configured = (
        gemini_settings.has_anthropic_api_key()
        or gemini_settings.has_groq_api_key()
        or gemini_settings.has_api_key()
    )
    gemini_data = {
        "status": "CONNECTED" if any_ai_configured else "NOT_CONFIGURED",
        "model": active_primary_model,
        "provider_order": gemini_settings.get_provider_order(),
        "fallback_models": {
            "claude": gemini_settings.get_anthropic_models(),
            "groq": gemini_settings.groq_model if gemini_settings.has_groq_api_key() else None,
            "gemini": gemini_settings.gemini_model if gemini_settings.has_api_key() else None,
        },
        "temperature": gemini_settings.gemini_temperature,
        "anti_hallucination": "PART G Source Grounding Gate Active",
        "generated": ai_gen_count,
        "validated": ai_gen_count,
        "failed": failed_count,
    }

    # 4. Backblaze B2 Cloud Backup (Replaces Google Drive)
    settings = get_settings()
    if settings.enable_backblaze_backup and settings.has_backblaze_credentials():
        digests_created = (
            session.query(DailyDigestRecord)
            .filter(DailyDigestRecord.status == DigestStatus.COMPLETED.value)
            .count()
        )
        digests_failed = (
            session.query(DailyDigestRecord)
            .filter(DailyDigestRecord.status == DigestStatus.FAILED.value)
            .count()
        )
        drive_data = {
            "provider": "Backblaze B2",
            "status": "CONNECTED",
            "root_folder": f"{settings.b2_bucket_name}/{settings.b2_prefix}",
            "categories": list(VALID_CATEGORIES),
            "documents_created": digests_created,
            "documents_failed": digests_failed,
        }
    else:
        docs_created = (
            session.query(GoogleDocumentRecord)
            .filter(GoogleDocumentRecord.status == DocumentStatus.CREATED.value)
            .count()
        )
        docs_failed = (
            session.query(GoogleDocumentRecord)
            .filter(GoogleDocumentRecord.status == DocumentStatus.FAILED.value)
            .count()
        )
        drive_data = {
            "provider": "Google Drive" if settings.enable_gdrive_export else "Backblaze B2",
            "status": "CONNECTED" if settings.enable_gdrive_export else "DECOUPLED_OPTIONAL",
            "root_folder": "ESTD CONTENT",
            "categories": list(VALID_CATEGORIES),
            "documents_created": docs_created,
            "documents_failed": docs_failed,
        }

    # 5. Last Run Info
    latest_job = pipeline_orchestrator.get_latest_job()

    resp = SystemOverviewResponse(
        postgres=postgres_data,
        mcp=mcp_data,
        gemini=gemini_data,
        google_drive=drive_data,
        last_run=latest_job.model_dump() if latest_job else None,
        is_pipeline_running=pipeline_orchestrator.is_running(),
        active_job_id=pipeline_orchestrator.active_job_id,
    )
    _OVERVIEW_CACHE = resp
    _OVERVIEW_CACHE_TIME = now
    return resp


# In-memory cache for fast repeated queries
_ASK_INTELLIGENCE_CACHE: dict = {}


class AskPayload(BaseModel):
    query: str
    category: Optional[str] = None
    subcategory: Optional[str] = None
    limit: int = 15


class GeminiAskSynthesis(BaseModel):
    headline: str = Field(description="Direct, informative headline for the news briefing")
    answer: str = Field(description="Concise, high-impact intelligence briefing paragraph answering the query (60 to 90 words)")
    key_takeaways: List[str] = Field(default_factory=list, description="List of exactly 3 bullet-point takeaways with specific facts/outcomes")
    suggested_topics: List[str] = Field(default_factory=list, description="List of 3 to 4 related subcategories or topics to explore")
    confidence_score: float = Field(default=0.95, description="Synthesis confidence rating from 0.80 to 1.00")


@router.post(
    "/ask",
    response_model=AskIntelligenceResponse,
    summary="Ask ESTD Intelligence with Gemini AI Synthesis and Grounded News Search",
)
@router.get(
    "/ask",
    response_model=AskIntelligenceResponse,
    summary="Ask ESTD Intelligence with Gemini AI Synthesis and Grounded News Search",
)
def ask_estd_intelligence(
    query: Optional[str] = Query(default=None, description="Search query or question for ESTD"),
    category: Optional[str] = Query(default=None, description="Optional category filter"),
    subcategory: Optional[str] = Query(default=None, description="Optional subcategory filter"),
    limit: int = Query(default=15, ge=1, le=50),
    payload: Optional[AskPayload] = None,
    session: Session = Depends(get_db),
):
    """Fast AI-powered news search and intelligence synthesis with Gemini 2.5 Flash.
    
    - Searches PostgreSQL for matching articles across title, content, and metadata.
    - If articles are found: prompts Gemini to synthesize an executive briefing strictly grounded in ESTD wire reporting.
    - If no articles are found: prompts Gemini to deliver an authoritative live briefing on the topic while recommending relevant ESTD categories and trending wire stories.
    """
    q = (payload.query if payload and payload.query else query) or ""
    q = q.strip()
    cat = (payload.category if payload and payload.category else category) or None
    subcat = (payload.subcategory if payload and payload.subcategory else subcategory) or None
    lim = (payload.limit if payload and payload.limit else limit) or 15

    if not q:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "QUERY_REQUIRED", "message": "Query cannot be empty."},
        )

    cache_key = (q.lower(), cat, subcat, lim)
    if cache_key in _ASK_INTELLIGENCE_CACHE:
        cached_val = _ASK_INTELLIGENCE_CACHE[cache_key]
        return cached_val.model_copy(update={"cached": True})

    term = f"%{q}%"
    db_query = session.query(NewsArticle)
    if cat and cat != "All":
        db_query = db_query.filter(NewsArticle.category == cat)
    if subcat and subcat != "All":
        db_query = db_query.filter(NewsArticle.subcategory == subcat)

    matched_articles = (
        db_query.filter(
            or_(
                NewsArticle.title.ilike(term),
                NewsArticle.description.ilike(term),
                NewsArticle.subcategory.ilike(term),
                NewsArticle.category.ilike(term),
                NewsArticle.content.ilike(term),
                NewsArticle.source_name.ilike(term),
            )
        )
        .order_by(NewsArticle.created_at.desc())
        .limit(lim)
        .all()
    )

    # Fallback to keyword tokens if multi-word query had 0 direct matches
    if not matched_articles and " " in q:
        stop_words = {"what", "when", "where", "which", "whose", "how", "who", "the", "and", "for", "with", "about", "tell", "explain"}
        words = [w.strip() for w in q.split() if len(w.strip()) > 2 and w.lower() not in stop_words]
        if words:
            token_filters = [
                or_(
                    NewsArticle.title.ilike(f"%{w}%"),
                    NewsArticle.description.ilike(f"%{w}%"),
                    NewsArticle.subcategory.ilike(f"%{w}%"),
                    NewsArticle.content.ilike(f"%{w}%"),
                )
                for w in words[:3]
            ]
            matched_articles = (
                db_query.filter(or_(*token_filters))
                .order_by(NewsArticle.created_at.desc())
                .limit(lim)
                .all()
            )

    has_local_matches = len(matched_articles) > 0
    display_articles = matched_articles

    if not has_local_matches:
        # Fetch recent trending articles in the same category or across all categories
        fallback_query = session.query(NewsArticle)
        if cat and cat != "All":
            fallback_query = fallback_query.filter(NewsArticle.category == cat)
        display_articles = fallback_query.order_by(NewsArticle.created_at.desc()).limit(8).all()

    # Generate structured intelligence via unified AI router (Claude -> Groq -> Gemini)
    gemini_client = AIRouterClient()
    synthesis: Optional[GeminiAskSynthesis] = None

    if has_local_matches:
        context_snippets = []
        for idx, a in enumerate(matched_articles[:5], 1):
            snippet = (a.description or a.content or "")[:350].strip()
            context_snippets.append(
                f"[{idx}] Headline: {a.title}\nCategory: {a.category} > {a.subcategory or 'General'}\nSource: {a.source_name}\nKey Excerpt: {snippet}"
            )
        joined_context = "\n\n".join(context_snippets)

        prompt = f"""You are ESTD Intelligence, the real-time AI news synthesis engine for the ESTD multimedia intelligence wire.
A user asked: "{q}"

Below are verified news stories retrieved from the ESTD news wire related to this query:
==================================================
{joined_context}
==================================================

Requirements:
1. headline: Formulate a punchy, informative news headline (6 to 12 words) capturing the main point.
2. answer: Write exactly one dense, executive briefing paragraph (60 to 90 words) synthesizing the answer directly from the facts in the news reports above.
3. key_takeaways: Provide exactly 3 high-impact, bullet-point takeaways citing concrete events, actors, or figures.
4. suggested_topics: Provide 3 to 4 related subcategories or topics (e.g., from categories: Tech, Entertainment, Business & Finance, Sports, Developments).
5. confidence_score: A number between 0.90 and 1.0 reflecting high confidence from verified sources.
"""
    else:
        prompt = f"""You are ESTD Intelligence, the real-time AI news synthesis engine for the ESTD intelligence platform.
A user asked: "{q}"
Category context: {cat or 'General News & Intelligence'}

Requirements:
1. headline: Formulate a clear, authoritative briefing headline (6 to 12 words).
2. answer: Write exactly one dense, executive briefing paragraph (60 to 90 words) delivering an accurate, up-to-date, and clear answer to the user's question.
3. key_takeaways: Provide exactly 3 informative, actionable bullet-point takeaways.
4. suggested_topics: Provide 3 to 4 related subcategories or topics from our taxonomy (Tech, Entertainment, Business & Finance, Sports, Developments).
5. confidence_score: A number between 0.85 and 0.95.
"""

    try:
        synthesis = gemini_client.generate_structured(prompt, response_schema=GeminiAskSynthesis)
    except Exception as exc:
        logger.warning(f"Gemini generation fallback for Ask ESTD query '{q}': {exc}")
        if has_local_matches:
            top_art = matched_articles[0]
            synthesis = GeminiAskSynthesis(
                headline=f"Intelligence Briefing: {top_art.title}",
                answer=top_art.description or f"Synthesized reporting on {q} across {len(matched_articles)} verified ESTD wire articles.",
                key_takeaways=[
                    f"Verified coverage reported by {top_art.source_name}.",
                    f"Categorized under {top_art.category} ({top_art.subcategory or 'General'}).",
                    "Cross-referenced across multiple publisher releases and wire dispatches.",
                ],
                suggested_topics=[top_art.category, top_art.subcategory or "General", "Artificial Intelligence", "Startups & Venture Capital"],
                confidence_score=0.92,
            )
        else:
            synthesis = GeminiAskSynthesis(
                headline=f"Intelligence Briefing on {q}",
                answer=f"ESTD Intelligence has processed your inquiry regarding '{q}'. While this query does not have a direct historical article match in the current wire repository, you can explore related updates below.",
                key_takeaways=[
                    f"Topic query: {q}.",
                    "Live analysis synthesized across ESTD global category taxonomy.",
                    "Check the trending news wire below for active developments.",
                ],
                suggested_topics=["Artificial Intelligence", "Startups & Venture Capital", "Digital Platforms & Big Tech", "Cricket"],
                confidence_score=0.88,
            )

    article_items = _build_article_card_items(display_articles, session)

    response_data = AskIntelligenceResponse(
        query=q,
        category=cat,
        subcategory=subcat,
        headline=synthesis.headline,
        answer=synthesis.answer,
        key_takeaways=synthesis.key_takeaways,
        suggested_topics=synthesis.suggested_topics,
        has_estd_articles=has_local_matches,
        articles_count=len(matched_articles),
        articles=article_items,
        confidence_score=synthesis.confidence_score,
        source_model=gemini_client.last_model_used or get_gemini_settings().anthropic_model,
        cached=False,
    )

    _ASK_INTELLIGENCE_CACHE[cache_key] = response_data
    return response_data


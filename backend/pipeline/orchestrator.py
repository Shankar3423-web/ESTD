"""Thin Pipeline Orchestration Coordinator for ESTD Backend.

Connects and executes the verified Steps 1–8 in sequence:
STEP 1: Source Collection (GNews, NewsData.io, RSS)
STEP 2: Article Extraction & Scraping
STEP 3: Content Cleaning & Normalization
STEP 4: Duplicate Detection (URL, Hash, Cosine Similarity)
STEP 5: PostgreSQL Persistence in Knowledge Source
STEP 6: MCP Access Layer Verification & Discovery
STEP 7: Gemini AI Processing & Generation
STEP 8: Google Docs Creation in Google Drive Category Folder
"""
import asyncio
from datetime import datetime, timezone
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import text

from backend.common.config.settings import get_settings
from backend.common.constants.categories import VALID_CATEGORIES, resolve_canonical_category
from backend.common.exceptions.custom_exceptions import (
    ProviderAuthenticationError,
    ProviderRateLimitError,
)
from backend.common.logging.logger import logger
from backend.database.connection.session import get_db_session, get_engine
from backend.database.models.duplicate_index_record import DuplicateIndexRecord
from backend.database.models.google_document_record import DocumentStatus, GoogleDocumentRecord
from backend.database.models.news_article import NewsArticle
from backend.pipeline.models import (
    PipelineJobResponse,
    PipelineJobStatus,
    PipelineMetrics,
    SourceProviderStatus,
    StepDetail,
    StepStatus,
)
from backend.step1_source_collection.models.news_item import NewsItem
from backend.step1_source_collection.services.source_collection_service import (
    SourceCollectionService,
)
from backend.step2_article_extraction.services.extraction_service import (
    ExtractionService,
)
from backend.step3_content_cleaning.models.cleaning_enums import CleaningStatus
from backend.step3_content_cleaning.services.content_cleaning_service import (
    ContentCleaningService,
)
from backend.step4_duplicate_detection.config import DuplicateDetectionConfig
from backend.step4_duplicate_detection.normalizers.url_normalizer import normalize_url
from backend.step4_duplicate_detection.services.duplicate_detection_service import (
    DuplicateDetectionService,
)
from backend.step5_knowledge_source.exceptions import ArticleDuplicateError
from backend.step5_knowledge_source.services.knowledge_service import (
    KnowledgeSourceService,
)
from backend.step6_mcp.services.mcp_service import MCPService
from backend.step7_content_generation.schemas.generation_request import (
    ArticleGenerationRequest,
)
from backend.step7_content_generation.services.mcp_generation_service import (
    MCPGenerationService,
)
from backend.google_drive_legacy.services.orchestrator import Step8Orchestrator


_ESTD_PIPELINE_ADVISORY_LOCK_ID = 87340192
_STUB_MEDIA_URL_MARKERS = (
    "/videoshow/",
    "/slideshow/",
    "/photogallery/",
    "/liveblog/",
    "/web-stories/",
)


class PipelineOrchestrator:
    """Singleton orchestrator managing background pipeline execution jobs."""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init_state()
            return cls._instance

    def _init_state(self):
        self.jobs: Dict[str, PipelineJobResponse] = {}
        self.active_job_id: Optional[str] = None
        self.latest_job_id: Optional[str] = None
        self.generated_summaries: Dict[int, str] = {}

    def get_job(self, job_id: str) -> Optional[PipelineJobResponse]:
        """Retrieve job state by ID."""
        return self.jobs.get(job_id)

    def get_latest_job(self) -> Optional[PipelineJobResponse]:
        """Retrieve the most recent job state."""
        if self.latest_job_id and self.latest_job_id in self.jobs:
            return self.jobs[self.latest_job_id]
        return None

    def is_running(self) -> bool:
        """Check if any pipeline job is actively executing."""
        if not self.active_job_id:
            return False
        active_job = self.jobs.get(self.active_job_id)
        return bool(active_job and active_job.status in (PipelineJobStatus.QUEUED, PipelineJobStatus.RUNNING))

    def create_job(
        self,
        categories: Optional[List[str]] = None,
        target_per_category: int = 1,
    ) -> PipelineJobResponse:
        """Create and queue a new pipeline execution job."""
        if self.is_running():
            raise RuntimeError(f"Pipeline job '{self.active_job_id}' is already executing.")

        job_id = f"job-{uuid.uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)

        raw_cats = categories or list(VALID_CATEGORIES)
        target_categories = []
        for c in raw_cats:
            rc = resolve_canonical_category(c)
            cat_name = rc if rc else c
            if cat_name in VALID_CATEGORIES and cat_name not in target_categories:
                target_categories.append(cat_name)
        if not target_categories:
            target_categories = list(VALID_CATEGORIES)

        steps = {
            "step1": StepDetail(step_number=1, name="Source Collection (GNews, NewsData, RSS)", status=StepStatus.PENDING),
            "step2": StepDetail(step_number=2, name="Article Scraping / Extraction", status=StepStatus.PENDING),
            "step3": StepDetail(step_number=3, name="Content Cleaning & Normalization", status=StepStatus.PENDING),
            "step4": StepDetail(step_number=4, name="Duplicate Detection & TF-IDF Cosine Similarity", status=StepStatus.PENDING),
            "step5": StepDetail(step_number=5, name="PostgreSQL Knowledge Base Persistence", status=StepStatus.PENDING),
            "step6": StepDetail(step_number=6, name="MCP Access Layer Verification", status=StepStatus.PENDING),
            "step7": StepDetail(step_number=7, name="Gemini AI Fact-Grounded Synthesis", status=StepStatus.PENDING),
            "step8": StepDetail(step_number=8, name="Backblaze B2 Cloud Backup", status=StepStatus.PENDING),
        }

        sources = {
            "gnews": SourceProviderStatus(provider="gnews", name="GNews API", status="PENDING"),
            "newsdata": SourceProviderStatus(provider="newsdata", name="NewsData.io API", status="PENDING"),
            "rss": SourceProviderStatus(provider="rss", name="RSS Curated Feeds", status="PENDING"),
        }

        job = PipelineJobResponse(
            job_id=job_id,
            status=PipelineJobStatus.QUEUED,
            current_step="QUEUED",
            progress=0,
            created_at=now,
            steps=steps,
            sources=sources,
            metrics=PipelineMetrics(),
        )

        self.jobs[job_id] = job
        self.active_job_id = job_id
        self.latest_job_id = job_id

        # Launch background task
        asyncio.create_task(self._execute_pipeline(job_id, target_categories, target_per_category))
        return job

    @staticmethod
    def _acquire_pipeline_advisory_lock() -> Tuple[Optional[Any], bool]:
        """Acquire a PostgreSQL session advisory lock to prevent concurrent runs across instances."""
        try:
            engine = get_engine()
            if engine.dialect.name != "postgresql":
                return None, True
            conn = engine.connect()
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": _ESTD_PIPELINE_ADVISORY_LOCK_ID},
                ).scalar()
            )
            if not acquired:
                conn.close()
                return None, False
            return conn, True
        except Exception as exc:
            logger.warning(f"Pipeline advisory lock check notice (proceeding with local lock): {exc}")
            return None, True

    @staticmethod
    def _release_pipeline_advisory_lock(conn: Optional[Any]) -> None:
        """Release the PostgreSQL session advisory lock if held."""
        if conn is None:
            return
        try:
            conn.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": _ESTD_PIPELINE_ADVISORY_LOCK_ID},
            )
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _is_stub_media_url(item: NewsItem) -> bool:
        """Return True for video/slideshow/liveblog stubs unless sufficient prose already exists."""
        url_lower = (item.url or "").lower()
        if any(marker in url_lower for marker in _STUB_MEDIA_URL_MARKERS):
            existing = (getattr(item, "content", None) or getattr(item, "description", None) or "").strip()
            return len(existing) < 400
        return False

    @classmethod
    def _filter_candidates_before_scrape(
        cls,
        all_collected_items: List[NewsItem],
        categories: List[str],
    ) -> Tuple[Dict[str, List[NewsItem]], int, int]:
        """Pre-filter stub URLs, batch URL duplicates, and historical PostgreSQL URLs before scraping."""
        candidates_by_cat: Dict[str, List[NewsItem]] = {c: [] for c in categories}
        seen_batch_urls: Set[str] = set()
        normalized_pairs: List[Tuple[NewsItem, str]] = []
        stubs_skipped = 0

        for item in all_collected_items:
            if item.category not in candidates_by_cat:
                continue
            if cls._is_stub_media_url(item):
                stubs_skipped += 1
                continue
            norm = normalize_url(item.url)
            if not norm or norm in seen_batch_urls:
                continue
            seen_batch_urls.add(norm)
            normalized_pairs.append((item, norm))

        existing_db_urls: Set[str] = set()
        if normalized_pairs:
            all_norms = [norm for _, norm in normalized_pairs]
            try:
                with get_db_session() as session:
                    for i in range(0, len(all_norms), 200):
                        chunk = all_norms[i : i + 200]
                        art_rows = (
                            session.query(NewsArticle.normalized_url)
                            .filter(NewsArticle.normalized_url.in_(chunk))
                            .all()
                        )
                        dup_rows = (
                            session.query(DuplicateIndexRecord.normalized_url)
                            .filter(DuplicateIndexRecord.normalized_url.in_(chunk))
                            .all()
                        )
                        existing_db_urls.update(r[0] for r in art_rows if r[0])
                        existing_db_urls.update(r[0] for r in dup_rows if r[0])
            except Exception as exc:
                logger.warning(f"Pre-scrape DB URL filter notice (continuing without pre-filter): {exc}")

        db_skipped = 0
        for item, norm in normalized_pairs:
            if norm in existing_db_urls:
                db_skipped += 1
                continue
            candidates_by_cat[item.category].append(item)

        return candidates_by_cat, db_skipped, stubs_skipped

    async def _execute_pipeline(
        self,
        job_id: str,
        categories: List[str],
        target_per_category: int,
    ) -> None:
        """Execute the end-to-end pipeline through existing Steps 1–8 services."""
        job = self.jobs[job_id]
        start_time = time.monotonic()
        job.started_at = datetime.now(timezone.utc)
        job.status = PipelineJobStatus.RUNNING
        logger.info(f"Starting ESTD pipeline execution {job_id} across {len(categories)} categories...")

        advisory_conn, lock_acquired = self._acquire_pipeline_advisory_lock()
        if not lock_acquired:
            msg = "Skipped: another ESTD instance is currently executing the pipeline against this PostgreSQL database."
            logger.warning(f"[AdvisoryLock] {msg}")
            job.current_step = "SKIPPED_CONCURRENT_LOCK"
            job.progress = 100
            job.status = PipelineJobStatus.COMPLETED
            job.completed_at = datetime.now(timezone.utc)
            job.duration_seconds = round(time.monotonic() - start_time, 2)
            job.last_error = msg
            self.active_job_id = None
            return

        mcp_service = None
        try:
            # =========================================================================
            # STEP 1: Source Collection
            # =========================================================================
            job.current_step = "SOURCE_COLLECTION"
            job.progress = 10
            step1 = job.steps["step1"]
            step1.status = StepStatus.RUNNING
            step1.started_at = datetime.now(timezone.utc)

            source_service = SourceCollectionService()
            all_collected_items: List[NewsItem] = []

            # 1. GNews (Cover all target categories with 1-RPS spacing & provider circuit breaker)
            try:
                gnews_limit = max(3, min(5, target_per_category))
                for idx, cat in enumerate(categories):
                    if idx > 0:
                        await asyncio.sleep(1.2)
                    try:
                        resp = await source_service.collect_from_gnews(category=cat, limit=gnews_limit)
                        all_collected_items.extend(resp.items)
                    except (ProviderRateLimitError, ProviderAuthenticationError) as rate_exc:
                        logger.warning(f"GNews provider limit/auth reached on '{cat}': {rate_exc}")
                        job.sources["gnews"].error = str(rate_exc)[:150]
                        break
                    except Exception as cat_exc:
                        logger.warning(f"GNews collection notice for '{cat}': {cat_exc}")
                gnews_items = [i for i in all_collected_items if i.source_type == "gnews"]
                job.sources["gnews"].status = "CONNECTED" if gnews_items else "WARNING"
                job.sources["gnews"].count = len(gnews_items)
            except Exception as exc:
                logger.warning(f"GNews collection notice: {exc}")
                job.sources["gnews"].status = "WARNING"
                job.sources["gnews"].error = str(exc)[:150]

            # 2. NewsData.io (Cover all canonical categories with rate spacing & circuit breaker)
            try:
                newsdata_limit = max(3, min(5, target_per_category))
                for idx, cat in enumerate(categories):
                    if idx > 0:
                        await asyncio.sleep(0.5)
                    try:
                        resp = await source_service.collect_from_newsdata(category=cat, limit=newsdata_limit)
                        all_collected_items.extend(resp.items)
                    except (ProviderRateLimitError, ProviderAuthenticationError) as rate_exc:
                        logger.warning(f"NewsData provider limit/auth reached on '{cat}': {rate_exc}")
                        job.sources["newsdata"].error = str(rate_exc)[:150]
                        break
                    except Exception as cat_exc:
                        logger.warning(f"NewsData collection notice for '{cat}': {cat_exc}")
                newsdata_items = [i for i in all_collected_items if i.source_type == "newsdata"]
                job.sources["newsdata"].status = "CONNECTED" if newsdata_items else "WARNING"
                job.sources["newsdata"].count = len(newsdata_items)
            except Exception as exc:
                logger.warning(f"NewsData collection notice: {exc}")
                job.sources["newsdata"].status = "WARNING"
                job.sources["newsdata"].error = str(exc)[:150]

            # 3. RSS Feeds (Deeper candidate pool so high-duplicate categories still hit target_per_category)
            try:
                rss_count = 0
                rss_limit = max(25, target_per_category * 5)
                for cat in categories:
                    resp = await source_service.collect_from_rss(category=cat, limit=rss_limit)
                    all_collected_items.extend(resp.items)
                    rss_count += len(resp.items)
                job.sources["rss"].status = "CONNECTED"
                job.sources["rss"].count = rss_count
            except Exception as exc:
                logger.warning(f"RSS collection notice: {exc}")
                job.sources["rss"].status = "WARNING"
                job.sources["rss"].error = str(exc)[:150]

            job.metrics.fetched = len(all_collected_items)
            step1.status = StepStatus.COMPLETED
            step1.completed_at = datetime.now(timezone.utc)
            step1.details = f"Collected {len(all_collected_items)} candidate articles across providers."
            logger.info(f"Step 1 Complete: {len(all_collected_items)} items fetched.")

            # Pre-filter historical DB URLs, batch dups, and video/slideshow stubs BEFORE scraping
            candidates_by_cat, pre_db_skipped, stubs_skipped = self._filter_candidates_before_scrape(
                all_collected_items, categories
            )
            job.metrics.duplicates_removed += pre_db_skipped
            logger.info(
                f"Pre-scrape filter complete: skipped {pre_db_skipped} existing DB URLs and {stubs_skipped} media stubs. "
                f"Fresh pool per category: " + ", ".join(f"{c}={len(v)}" for c, v in candidates_by_cat.items())
            )

            # =========================================================================
            # STEP 2: Article Extraction / Scraping (Concurrent per-category target fill)
            # =========================================================================
            job.current_step = "SCRAPING"
            job.progress = 25
            step2 = job.steps["step2"]
            step2.status = StepStatus.RUNNING
            step2.started_at = datetime.now(timezone.utc)

            extraction_service = ExtractionService()
            scraped_articles = []
            scrape_semaphore = asyncio.Semaphore(5)

            async def _extract_with_limit(item: NewsItem):
                async with scrape_semaphore:
                    return await extraction_service.extract_article(item, force_fetch=True)

            # Pull chunks per category until we have (target_per_category + 2) full-prose articles buffer
            for cat in categories:
                cat_pool = candidates_by_cat.get(cat, [])
                desired_buffer = target_per_category + 2
                cat_valid = []
                chunk_size = max(4, target_per_category)

                for offset in range(0, len(cat_pool), chunk_size):
                    if len(cat_valid) >= desired_buffer:
                        break
                    chunk = cat_pool[offset : offset + chunk_size]
                    results = await asyncio.gather(
                        *[_extract_with_limit(item) for item in chunk],
                        return_exceptions=True,
                    )
                    for extracted in results:
                        if isinstance(extracted, Exception):
                            logger.debug(f"Extraction skipped in {cat}: {extracted}")
                            continue
                        clean_body = (extracted.content or "").strip()
                        has_full_prose = len(clean_body) >= 400 or (
                            len(clean_body) >= 250
                            and "\n\n" in clean_body
                            and clean_body[-1] in ".!?\"”')]।"
                        )
                        if extracted.extraction_status != "EXTRACTION_FAILED" and has_full_prose:
                            cat_valid.append(extracted)
                            job.metrics.scraped += 1
                            if len(cat_valid) >= desired_buffer:
                                break

                scraped_articles.extend(cat_valid)
                logger.info(f"Step 2 [{cat}]: {len(cat_valid)} full-prose articles extracted (from {len(cat_pool)} fresh candidates).")

            step2.status = StepStatus.COMPLETED
            step2.completed_at = datetime.now(timezone.utc)
            step2.details = f"Scraped and extracted body content for {len(scraped_articles)} articles."
            logger.info(f"Step 2 Complete: {len(scraped_articles)} articles scraped.")

            # =========================================================================
            # STEP 3: Content Cleaning & Normalization
            # =========================================================================
            job.current_step = "CONTENT_CLEANING"
            job.progress = 40
            step3 = job.steps["step3"]
            step3.status = StepStatus.RUNNING
            step3.started_at = datetime.now(timezone.utc)

            cleaning_service = ContentCleaningService()
            cleaned_articles = []

            for extracted in scraped_articles:
                try:
                    cleaned = cleaning_service.clean_article(extracted)
                    if (
                        cleaned.cleaning_status == CleaningStatus.SUCCESS
                        and cleaned.cleaned_content
                        and len(cleaned.cleaned_content.strip()) >= 200
                    ):
                        cleaned_articles.append(cleaned)
                        job.metrics.cleaned += 1
                except Exception as exc:
                    logger.debug(f"Cleaning error: {exc}")

            step3.status = StepStatus.COMPLETED
            step3.completed_at = datetime.now(timezone.utc)
            step3.details = f"Cleaned and normalized {len(cleaned_articles)} articles."
            logger.info(f"Step 3 Complete: {len(cleaned_articles)} articles cleaned.")

            # =========================================================================
            # STEP 4: Duplicate Detection (URL, SHA-256, TF-IDF Cosine Similarity)
            # =========================================================================
            job.current_step = "DUPLICATE_DETECTION"
            job.progress = 55
            step4 = job.steps["step4"]
            step4.status = StepStatus.RUNNING
            step4.started_at = datetime.now(timezone.utc)

            unique_check_results = []
            with get_db_session() as session:
                dedup_service = DuplicateDetectionService(
                    config=DuplicateDetectionConfig(
                        enable_historical_detection=True,
                        persist_unique_articles=True,
                    )
                )
                for cleaned in cleaned_articles:
                    try:
                        dedup_result = dedup_service.check_article(cleaned, session=session)
                        if dedup_result.status == "unique":
                            unique_check_results.append(dedup_result)
                        else:
                            job.metrics.duplicates_removed += 1
                    except Exception as exc:
                        logger.debug(f"Deduplication check error: {exc}")
                session.commit()

            step4.status = StepStatus.COMPLETED
            step4.completed_at = datetime.now(timezone.utc)
            step4.details = (
                f"Identified {len(unique_check_results)} unique articles; "
                f"{job.metrics.duplicates_removed} duplicates filtered."
            )
            logger.info(f"Step 4 Complete: {len(unique_check_results)} unique items identified.")

            # =========================================================================
            # STEP 5: PostgreSQL Knowledge Source Persistence
            # =========================================================================
            job.current_step = "POSTGRESQL_STORAGE"
            job.progress = 70
            step5 = job.steps["step5"]
            step5.status = StepStatus.RUNNING
            step5.started_at = datetime.now(timezone.utc)

            knowledge_service = KnowledgeSourceService()
            persisted_article_ids: List[int] = []
            persisted_by_cat: Dict[str, List[int]] = {c: [] for c in categories}

            for result in unique_check_results:
                cat_key = getattr(result.article, "category", None)
                if cat_key and len(persisted_by_cat.get(cat_key, [])) >= target_per_category:
                    continue
                try:
                    with get_db_session() as session:
                        persisted = knowledge_service.persist_from_step4(result, session=session)
                        persisted_article_ids.append(persisted.id)
                        persisted_by_cat.setdefault(persisted.category, []).append(persisted.id)
                        job.metrics.stored_in_postgres += 1
                except ArticleDuplicateError:
                    job.metrics.duplicates_removed += 1
                except Exception as exc:
                    logger.warning(f"Persistence error for article: {exc}")

            logger.info(
                "Step 5 per-category persisted counts: "
                + ", ".join(f"{c}={len(persisted_by_cat.get(c, []))}" for c in categories)
            )

            step5.status = StepStatus.COMPLETED
            step5.completed_at = datetime.now(timezone.utc)
            step5.details = f"Persisted {len(persisted_article_ids)} new articles into PostgreSQL."
            logger.info(f"Step 5 Complete: {len(persisted_article_ids)} articles stored in PostgreSQL.")

            # Immediately clear dashboard & knowledge caches after Step 5 so newly scraped articles appear without waiting for Step 7
            try:
                from backend.pipeline.router import clear_dashboard_cache
                from backend.step5_knowledge_source.apis.routes import _invalidate_knowledge_cache
                clear_dashboard_cache()
                _invalidate_knowledge_cache()
            except Exception:
                pass

            # =========================================================================
            # STEP 6: MCP Access Layer Verification
            # =========================================================================
            job.current_step = "MCP_ACCESS"
            job.progress = 78
            step6 = job.steps["step6"]
            step6.status = StepStatus.RUNNING
            step6.started_at = datetime.now(timezone.utc)

            mcp_service = MCPService()
            mcp_gen_service = MCPGenerationService(mcp_service=mcp_service)

            # Query knowledge source articles through MCP
            eligible_mcp_articles = mcp_gen_service.list_eligible_articles(limit=25)
            step6.status = StepStatus.COMPLETED
            step6.completed_at = datetime.now(timezone.utc)
            step6.details = f"MCP layer operational. Discovered {len(eligible_mcp_articles)} eligible articles via MCP."
            logger.info(f"Step 6 Complete: MCP queried {len(eligible_mcp_articles)} eligible articles.")

            # Determine articles to generate: interleave across categories so every category gets Step 7 coverage
            articles_to_generate_ids: List[int] = []
            if persisted_article_ids:
                max_cat_len = max((len(ids) for ids in persisted_by_cat.values()), default=0)
                for idx in range(max_cat_len):
                    for cat_ids in persisted_by_cat.values():
                        if idx < len(cat_ids):
                            articles_to_generate_ids.append(cat_ids[idx])

            settings = get_settings()
            max_to_process = min(
                max(1, target_per_category * len(categories)),
                max(1, settings.step7_max_per_run),
            )

            # Backfill any remaining slots (or if no new articles were persisted) with FAILED / PUBLISHED articles
            if len(articles_to_generate_ids) < max_to_process:
                with get_db_session() as session:
                    pending_rows = (
                        session.query(NewsArticle)
                        .filter(NewsArticle.qa_status.in_(["FAILED", "PUBLISHED", "DRAFT"]))
                        .filter(NewsArticle.id.notin_(articles_to_generate_ids) if articles_to_generate_ids else True)
                        .order_by(NewsArticle.id.desc())
                        .limit((max_to_process - len(articles_to_generate_ids)) * 3)
                        .all()
                    )
                    for row in pending_rows:
                        ent = row.entities if isinstance(row.entities, dict) else {}
                        if ent.get("tldr") and "###" in (row.content or ""):
                            continue
                        articles_to_generate_ids.append(row.id)
                        if len(articles_to_generate_ids) >= max_to_process:
                            break

            if not articles_to_generate_ids:
                with get_db_session() as session:
                    existing_docs = {
                        r.article_id
                        for r in session.query(GoogleDocumentRecord.article_id)
                        .filter(GoogleDocumentRecord.status == DocumentStatus.CREATED.value)
                        .all()
                    }
                    candidates = [a.id for a in eligible_mcp_articles if a.id not in existing_docs]
                    if not candidates:
                        candidates = [a.id for a in eligible_mcp_articles[:max_to_process]]
                    articles_to_generate_ids.extend(candidates[:max_to_process])

            # Limit generation count to target_per_category * categories
            articles_to_generate_ids = articles_to_generate_ids[:max_to_process]

            # =========================================================================
            # STEP 7: AI Synthesis (Claude -> Groq -> Gemini via MCP)
            # =========================================================================
            job.current_step = "AI_GENERATION"
            job.progress = 86
            step7 = job.steps["step7"]
            step7.status = StepStatus.RUNNING
            step7.started_at = datetime.now(timezone.utc)

            generated_news_map = {}
            quota_exhausted_msg = None
            last_provider_used: Optional[str] = None
            for idx, art_id in enumerate(articles_to_generate_ids):
                if idx > 0:
                    if last_provider_used == "claude":
                        time.sleep(0.5)  # Claude workspace supports 4,000 RPM
                    elif last_provider_used == "groq":
                        time.sleep(12.0)  # Respect Groq free-tier 8,000 TPM limit
                    else:
                        time.sleep(3.5)  # Respect Gemini free-tier RPM limits
                try:
                    req = ArticleGenerationRequest(article_id=art_id)
                    gen_response = mcp_gen_service.generate_from_mcp_article(req)
                    last_provider_used = getattr(
                        mcp_gen_service.generation_service, "last_provider_used", None
                    )
                    if gen_response.success and gen_response.data:
                        generated_news_map[art_id] = gen_response.data
                        self.generated_summaries[art_id] = gen_response.data.summary
                        job.metrics.ai_generated += 1

                        # Persist Gemini AI synthesized report and QA status into PostgreSQL
                        from backend.step7_content_generation.services.generation_service import (
                            _unescape_text,
                            clean_source_display_name,
                        )

                        with get_db_session() as session:
                            art_record = session.query(NewsArticle).filter(NewsArticle.id == art_id).first()
                            if art_record:
                                raw_title = art_record.title or ""
                                gen_title = (getattr(gen_response.data, "title", None) or "").strip()
                                has_non_ascii_title = any(ord(ch) > 127 for ch in raw_title)
                                # Replace non-English/garbled source headlines with clean English generated title
                                if gen_title and (has_non_ascii_title or art_record.language not in (None, "", "en")):
                                    art_record.title = gen_title

                                art_record.description = _unescape_text(gen_response.data.summary)
                                raw_body = (
                                    getattr(gen_response.data, "formatted_body", None)
                                    or getattr(gen_response.data, "content", "")
                                    or art_record.content
                                )
                                art_record.content = _unescape_text(raw_body)
                                art_record.source_name = clean_source_display_name(
                                    art_record.source_name or getattr(gen_response.data, "source_name", None),
                                    art_record.url or "",
                                )

                                # Persist structured editorial intelligence into entities JSON for frontend rendering
                                existing_entities = dict(art_record.entities) if isinstance(art_record.entities, dict) else {}
                                if raw_title and art_record.title != raw_title:
                                    existing_entities["original_title"] = raw_title
                                if getattr(gen_response.data, "subtitle", None):
                                    existing_entities["subtitle"] = gen_response.data.subtitle
                                tldr_items = getattr(gen_response.data, "tldr", None) or []
                                if tldr_items:
                                    existing_entities["tldr"] = [
                                        t.model_dump() if hasattr(t, "model_dump") else dict(t)
                                        for t in tldr_items[:3]
                                    ]
                                if getattr(gen_response.data, "key_quote", None):
                                    existing_entities["key_quote"] = gen_response.data.key_quote
                                    existing_entities["key_quote_author"] = (
                                        getattr(gen_response.data, "key_quote_author", None)
                                        or art_record.source_name
                                    )
                                takeaways = getattr(gen_response.data, "takeaways", None) or []
                                if takeaways:
                                    existing_entities["takeaways"] = [str(x).strip() for x in takeaways[:4] if str(x).strip()]
                                topics = getattr(gen_response.data, "topics", None) or []
                                if topics:
                                    existing_entities["topics"] = [str(x).strip() for x in topics[:8] if str(x).strip()]
                                art_record.entities = existing_entities

                                # Guarantee canonical subcategory and FK resolution
                                from backend.common.taxonomy.subcategory_classifier import (
                                    classify_article_subcategory,
                                )
                                from backend.database.repositories.category_repository import SubcategoryRepository

                                candidate_sub = getattr(gen_response.data, "subcategory", None) or art_record.subcategory
                                resolved_sub, sub_id = classify_article_subcategory(
                                    category=art_record.category,
                                    title=art_record.title or "",
                                    content=art_record.content or art_record.description or "",
                                    current_sub=candidate_sub,
                                )
                                art_record.subcategory = resolved_sub
                                sub_rec = SubcategoryRepository.get_by_name(session, resolved_sub)
                                art_record.subcategory_id = sub_rec.id if sub_rec else sub_id

                                art_record.qa_status = "APPROVED"
                                session.commit()
                    else:
                        with get_db_session() as session:
                            art_record = session.query(NewsArticle).filter(NewsArticle.id == art_id).first()
                            if art_record:
                                ent = art_record.entities if isinstance(art_record.entities, dict) else {}
                                if not (ent.get("tldr") and "###" in (art_record.content or "")):
                                    art_record.qa_status = "FAILED"
                                    session.commit()
                except Exception as exc:
                    err_str = str(exc)
                    is_quota_err = any(
                        tok in err_str.lower()
                        for tok in (
                            "429",
                            "402",
                            "resource_exhausted",
                            "rate_limit_exceeded",
                            "ratelimiterror",
                            "tokens per day",
                            "all configured ai providers exhausted",
                            "credit balance",
                        )
                    )
                    logger.warning(f"Step 7 AI generation warning for article {art_id}: {exc}")
                    if is_quota_err:
                        # Quota exhausted: keep article PUBLISHED (pending next scheduled run) and stop circuit
                        try:
                            with get_db_session() as session:
                                art_record = session.query(NewsArticle).filter(NewsArticle.id == art_id).first()
                                if art_record and art_record.qa_status != "APPROVED":
                                    art_record.qa_status = "PUBLISHED"
                                    session.commit()
                        except Exception:
                            pass
                        quota_exhausted_msg = (
                            f"Generated {len(generated_news_map)} articles; paused remaining batch as PUBLISHED due to API quota limit."
                        )
                        logger.warning(f"[Circuit Breaker] {quota_exhausted_msg}")
                        break

                    job.metrics.failed += 1
                    try:
                        with get_db_session() as session:
                            art_record = session.query(NewsArticle).filter(NewsArticle.id == art_id).first()
                            if art_record:
                                ent = art_record.entities if isinstance(art_record.entities, dict) else {}
                                if not (ent.get("tldr") and "###" in (art_record.content or "")):
                                    art_record.qa_status = "FAILED"
                                    session.commit()
                    except Exception:
                        pass

            step7.status = StepStatus.COMPLETED
            step7.completed_at = datetime.now(timezone.utc)
            step7.details = quota_exhausted_msg or f"Generated {len(generated_news_map)} fact-grounded ESTD articles via AI router."
            logger.info(f"Step 7 Complete: {len(generated_news_map)} articles generated.")

            # Clear caches immediately after Step 7 so AI-enriched headlines/summaries show up right away
            try:
                from backend.pipeline.router import clear_dashboard_cache
                from backend.step5_knowledge_source.apis.routes import _invalidate_knowledge_cache
                clear_dashboard_cache()
                _invalidate_knowledge_cache()
            except Exception:
                pass

            # =========================================================================
            # STEP 8: Backblaze B2 Cloud Storage (Nightly Digest Archive)
            # =========================================================================
            job.current_step = "BACKBLAZE_BACKUP"
            job.progress = 94
            step8 = job.steps["step8"]
            step8.started_at = datetime.now(timezone.utc)

            settings = get_settings()
            if settings.enable_backblaze_backup and settings.has_backblaze_credentials():
                step8.status = StepStatus.COMPLETED
                step8.completed_at = datetime.now(timezone.utc)
                step8.details = (
                    f"Backblaze B2 Nightly Digest backup active (bucket '{settings.b2_bucket_name}', "
                    f"scheduled at {settings.daily_digest_time} IST)."
                )
                logger.info(step8.details)
            elif not settings.enable_gdrive_export:
                step8.status = StepStatus.SKIPPED
                step8.completed_at = datetime.now(timezone.utc)
                step8.details = "Cloud backup export disabled (ENABLE_BACKBLAZE_BACKUP=false)."
                logger.info("Step 8 Skipped: Cloud backup export is disabled.")
            else:
                step8.status = StepStatus.RUNNING
                step8_orchestrator = Step8Orchestrator()
                # Ensure folder hierarchy is verified
                step8_orchestrator.folder_resolver.initialize_hierarchy(force_refresh=False)

                docs_created_count = 0
                for art_id, generated_news in generated_news_map.items():
                    try:
                        with get_db_session() as session:
                            doc_resp = step8_orchestrator.process_approved_content(
                                news=generated_news,
                                article_id=art_id,
                                session=session,
                            )
                            if doc_resp.success:
                                docs_created_count += 1
                                job.metrics.docs_created += 1
                    except Exception as exc:
                        logger.warning(f"Step 8 Google Docs creation warning for article {art_id}: {exc}")
                        job.metrics.failed += 1

                step8.status = StepStatus.COMPLETED
                step8.completed_at = datetime.now(timezone.utc)
                step8.details = f"Created and routed {docs_created_count} documents in Google Drive category folders."
                logger.info(f"Step 8 Complete: {docs_created_count} Google Documents created.")

            # =========================================================================
            # STEP 10: Refresh Dynamic Weekly Radar from Newly Ingested Articles
            # =========================================================================
            try:
                from backend.step10_weekly_radar.services.radar_service import RadarService
                RadarService().refresh_weekly_radar(force=True)
            except Exception as radar_exc:
                logger.warning(f"Weekly Radar refresh notice after pipeline run: {radar_exc}")

            # Clear dashboard caches so newly ingested articles appear immediately
            try:
                from backend.pipeline.router import clear_dashboard_cache
                from backend.step5_knowledge_source.apis.routes import _invalidate_knowledge_cache
                clear_dashboard_cache()
                _invalidate_knowledge_cache()
            except Exception:
                pass

            # =========================================================================
            # FINALIZE JOB
            # =========================================================================
            job.current_step = "COMPLETED"
            job.progress = 100
            job.status = PipelineJobStatus.COMPLETED
            job.completed_at = datetime.now(timezone.utc)
            job.duration_seconds = round(time.monotonic() - start_time, 2)
            logger.info(f"ESTD pipeline job {job_id} COMPLETED successfully in {job.duration_seconds}s.")

        except Exception as exc:
            job.status = PipelineJobStatus.FAILED
            job.completed_at = datetime.now(timezone.utc)
            job.duration_seconds = round(time.monotonic() - start_time, 2)
            job.last_error = f"Pipeline execution failed: {str(exc)[:300]}"
            logger.exception(f"ESTD pipeline job {job_id} FAILED: {exc}")

        finally:
            if mcp_service is not None:
                try:
                    mcp_service.close()
                except Exception:
                    pass
            self._release_pipeline_advisory_lock(advisory_conn)
            self.active_job_id = None


# Singleton instance
pipeline_orchestrator = PipelineOrchestrator()

"""Daily Category Digest service for aggregating articles and uploading backups to Backblaze B2."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from backend.common.config.settings import get_settings
from backend.common.logging.logger import logger
from backend.database.connection.session import get_db_session
from backend.database.models.daily_digest_record import DailyDigestRecord, DigestStatus
from backend.database.models.news_article import NewsArticle
from backend.common.constants.categories import VALID_CATEGORIES as FINAL_CATEGORIES
from backend.step8_backblaze_output.services.backblaze_service import BackblazeStorageService
from backend.step8_backblaze_output.services.digest_formatter import DigestFormatter

IST_TZ = timezone(timedelta(hours=5, minutes=30))


class DailyDigestService:
    """Orchestrates daily category digest generation, formatting, and Backblaze B2 archival."""

    def __init__(
        self,
        storage_service: Optional[BackblazeStorageService] = None,
    ):
        self.storage_service = storage_service or BackblazeStorageService()

    def get_articles_for_digest(
        self,
        category: str,
        target_date: date,
        session: Session,
        fallback_recent: bool = True,
        max_limit: int = 500,
    ) -> List[NewsArticle]:
        """Fetch all articles stored for a category on target_date (IST day boundaries).

        If no articles exist on target_date and fallback_recent is True,
        falls back to the most recent articles in that category.
        """
        start_dt = datetime.combine(target_date, time.min).replace(tzinfo=IST_TZ).astimezone(timezone.utc)
        end_dt = datetime.combine(target_date, time.max).replace(tzinfo=IST_TZ).astimezone(timezone.utc)

        query = (
            session.query(NewsArticle)
            .filter(NewsArticle.category == category)
            .filter(NewsArticle.created_at >= start_dt)
            .filter(NewsArticle.created_at <= end_dt)
            .order_by(NewsArticle.created_at.desc())
        )
        articles = query.limit(max_limit).all()

        if not articles and fallback_recent:
            articles = (
                session.query(NewsArticle)
                .filter(NewsArticle.category == category)
                .order_by(NewsArticle.created_at.desc())
                .limit(max_limit)
                .all()
            )
            if articles:
                logger.info(
                    f"Target date {target_date} had 0 articles for '{category}'. "
                    f"Fell back to {len(articles)} recent available articles."
                )

        return articles

    def generate_category_digest(
        self,
        category: str,
        target_date: Optional[date] = None,
        dry_run: bool = False,
        force: bool = False,
        max_articles: int = 500,
        session: Optional[Session] = None,
    ) -> Dict[str, Any]:
        """Generate, format, and upload one category digest file to Backblaze B2."""
        settings = get_settings()
        digest_date = target_date or datetime.now(IST_TZ).date()
        file_format = (settings.b2_file_format or "md").strip().lower().lstrip(".")
        end_of_day_utc = datetime.combine(digest_date, time(23, 59, 0)).replace(tzinfo=IST_TZ).astimezone(timezone.utc)

        def _execute(s: Session) -> Dict[str, Any]:
            existing_record = (
                s.query(DailyDigestRecord)
                .filter(
                    DailyDigestRecord.digest_date == digest_date,
                    DailyDigestRecord.category == category,
                )
                .first()
            )

            # Skip only if the end-of-day final backup (>= 23:59 IST) already completed
            already_finalized = bool(
                existing_record
                and existing_record.status == DigestStatus.COMPLETED.value
                and existing_record.updated_at is not None
                and existing_record.updated_at >= end_of_day_utc
            )
            if already_finalized and not force and not dry_run:
                logger.info(
                    f"Digest for '{category}' on {digest_date} already exists in Backblaze B2 "
                    f"(File ID: {existing_record.google_document_id}). Skipping."
                )
                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "ALREADY_EXISTS",
                    "storage_provider": "backblaze_b2",
                    "article_count": existing_record.article_count,
                    "b2_file_id": existing_record.google_document_id,
                    "b2_url": existing_record.google_document_url,
                    "b2_location": existing_record.google_drive_folder_id,
                    "google_document_id": existing_record.google_document_id,
                    "google_document_url": existing_record.google_document_url,
                }

            articles = self.get_articles_for_digest(
                category,
                digest_date,
                s,
                max_limit=max_articles,
            )

            if not articles:
                logger.warning(f"No articles found for category '{category}' on {digest_date}.")
                if not dry_run:
                    if not existing_record:
                        existing_record = DailyDigestRecord(
                            digest_date=digest_date,
                            category=category,
                            article_count=0,
                            status=DigestStatus.EMPTY.value,
                        )
                        s.add(existing_record)
                    else:
                        existing_record.status = DigestStatus.EMPTY.value
                        existing_record.article_count = 0
                    s.commit()

                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "EMPTY",
                    "storage_provider": "backblaze_b2",
                    "article_count": 0,
                    "message": f"No articles available for category '{category}' on {digest_date}.",
                }

            doc_title = DigestFormatter.build_document_title(category, digest_date)
            doc_content = DigestFormatter.format_for_storage(
                category=category,
                digest_date=digest_date,
                articles=articles,
                file_format=file_format,
            )
            object_key = self.storage_service.build_object_key(
                category=category,
                digest_date_str=digest_date.strftime("%Y-%m-%d"),
                file_format=file_format,
            )

            if dry_run:
                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "DRY_RUN_SUCCESS",
                    "storage_provider": "backblaze_b2",
                    "article_count": len(articles),
                    "title": doc_title,
                    "b2_file_name": object_key,
                    "character_count": len(doc_content),
                    "preview": doc_content[:600] + "\n...",
                }

            if not settings.enable_backblaze_backup:
                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "SKIPPED_DISABLED",
                    "storage_provider": "backblaze_b2",
                    "article_count": len(articles),
                    "message": "ENABLE_BACKBLAZE_BACKUP is false in settings.",
                }

            logger.info(
                f"Uploading Daily Digest '{object_key}' ({len(articles)} stories) to Backblaze B2..."
            )
            try:
                upload_resp = self.storage_service.upload_text_file(
                    object_key=object_key,
                    content=doc_content,
                    file_format=file_format,
                )

                file_id = upload_resp.get("file_id")
                file_url = upload_resp.get("s3_url") or upload_resp.get("download_url")
                location_label = f"{upload_resp.get('bucket_name')}/{object_key}"

                if not existing_record:
                    existing_record = DailyDigestRecord(
                        digest_date=digest_date,
                        category=category,
                        article_count=len(articles),
                        google_document_id=file_id,
                        google_document_url=file_url,
                        google_drive_folder_id=location_label,
                        status=DigestStatus.COMPLETED.value,
                    )
                    s.add(existing_record)
                else:
                    existing_record.article_count = len(articles)
                    existing_record.google_document_id = file_id
                    existing_record.google_document_url = file_url
                    existing_record.google_drive_folder_id = location_label
                    existing_record.status = DigestStatus.COMPLETED.value
                    existing_record.error_message = None
                    existing_record.updated_at = datetime.now(timezone.utc)

                s.commit()
                logger.info(f"Daily Digest for '{category}' uploaded to Backblaze B2: {location_label}")

                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "COMPLETED",
                    "storage_provider": "backblaze_b2",
                    "article_count": len(articles),
                    "b2_file_id": file_id,
                    "b2_file_name": upload_resp.get("file_name"),
                    "b2_bucket_name": upload_resp.get("bucket_name"),
                    "b2_size_bytes": upload_resp.get("content_length"),
                    "b2_sha1": upload_resp.get("content_sha1"),
                    "b2_url": file_url,
                    "google_document_id": file_id,
                    "google_document_url": file_url,
                }

            except Exception as upload_exc:
                err_str = str(upload_exc)
                logger.error(f"Failed uploading Daily Digest for '{category}' to Backblaze B2: {err_str}")
                if not existing_record:
                    existing_record = DailyDigestRecord(
                        digest_date=digest_date,
                        category=category,
                        article_count=len(articles),
                        status=DigestStatus.FAILED.value,
                        error_message=err_str[:1000],
                    )
                    s.add(existing_record)
                else:
                    existing_record.status = DigestStatus.FAILED.value
                    existing_record.error_message = err_str[:1000]
                s.commit()

                return {
                    "category": category,
                    "date": str(digest_date),
                    "status": "FAILED",
                    "storage_provider": "backblaze_b2",
                    "article_count": len(articles),
                    "error": err_str,
                }

        if session is not None:
            return _execute(session)
        with get_db_session() as new_session:
            return _execute(new_session)

    def generate_all_digests_for_date(
        self,
        target_date: Optional[date] = None,
        categories: Optional[List[str]] = None,
        dry_run: bool = False,
        force: bool = False,
        max_articles: int = 500,
    ) -> Dict[str, Any]:
        """Compile and upload daily digests across all configured categories for the target date."""
        digest_date = target_date or datetime.now(IST_TZ).date()
        target_categories = categories or list(FINAL_CATEGORIES)

        results = []
        errors = []

        logger.info(
            f"Starting Backblaze B2 Daily Digest compilation for {digest_date} across "
            f"{len(target_categories)} categories (dry_run={dry_run}, force={force}, max_articles={max_articles})..."
        )

        for cat in target_categories:
            try:
                res = self.generate_category_digest(
                    category=cat,
                    target_date=digest_date,
                    dry_run=dry_run,
                    force=force,
                    max_articles=max_articles,
                )
                results.append(res)
            except Exception as exc:
                logger.error(f"Error generating daily digest for category '{cat}': {exc}", exc_info=True)
                errors.append({"category": cat, "error": str(exc)})

        return {
            "date": str(digest_date),
            "storage_provider": "backblaze_b2",
            "dry_run": dry_run,
            "total_categories": len(target_categories),
            "successful_digests": len(results),
            "failed_categories": len(errors),
            "digests": results,
            "errors": errors,
        }

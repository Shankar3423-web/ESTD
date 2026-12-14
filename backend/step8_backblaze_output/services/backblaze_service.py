"""Backblaze B2 Cloud Storage service for Step 8 Daily Digest backups."""
import base64
from dataclasses import dataclass
import hashlib
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from backend.common.config.settings import Settings, get_settings
from backend.common.logging.logger import logger
from backend.step8_backblaze_output.exceptions import DocumentCreationError


B2_AUTH_URL = "https://api.backblazeb2.com/b2api/v2/b2_authorize_account"

CONTENT_TYPE_MAP = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json; charset=utf-8",
}


@dataclass
class _B2AuthSession:
    """Cached Backblaze B2 authorization context."""
    api_url: str
    download_url: str
    s3_api_url: str
    authorization_token: str
    account_id: str
    bucket_id: Optional[str] = None
    bucket_name: Optional[str] = None


class BackblazeStorageService:
    """Uploads and lists compiled news digest files in Backblaze B2 via Native B2 API."""

    def __init__(self, settings: Optional[Settings] = None, timeout_seconds: float = 30.0):
        self.settings = settings or get_settings()
        self.timeout_seconds = timeout_seconds
        self._auth: Optional[_B2AuthSession] = None

    @staticmethod
    def sanitize_path_segment(name: str) -> str:
        """Normalize category or filename segment into a clean URL/object-safe token."""
        cleaned = name.replace("&", "and")
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", cleaned).strip("-")
        return cleaned or "General"

    def build_object_key(self, category: str, digest_date_str: str, file_format: Optional[str] = None) -> str:
        """Build an organized object key inside the Backblaze B2 bucket."""
        fmt = (file_format or self.settings.b2_file_format or "md").strip().lower().lstrip(".")
        if fmt not in CONTENT_TYPE_MAP:
            fmt = "md"
        prefix = (self.settings.b2_prefix or "estd/daily-digests").strip("/")
        cat_folder = self.sanitize_path_segment(category)
        filename = f"ESTD-Daily-Digest-{cat_folder}-{digest_date_str}.{fmt}"
        return f"{prefix}/{digest_date_str}/{cat_folder}/{filename}" if prefix else f"{digest_date_str}/{cat_folder}/{filename}"

    def _authorize(self, force_refresh: bool = False) -> _B2AuthSession:
        """Authenticate against Backblaze B2 using B2_KEY_ID and B2_APPLICATION_KEY."""
        if self._auth is not None and not force_refresh:
            return self._auth

        key_id = self.settings.get_b2_key_id()
        app_key = self.settings.get_b2_application_key()
        basic_token = base64.b64encode(f"{key_id}:{app_key}".encode("utf-8")).decode("ascii")

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.get(
                    B2_AUTH_URL,
                    headers={"Authorization": f"Basic {basic_token}"},
                )
        except Exception as exc:
            raise DocumentCreationError(f"Backblaze B2 authorization request failed: {exc}")

        if resp.status_code != 200:
            raise DocumentCreationError(
                f"Backblaze B2 authorization failed (HTTP {resp.status_code}): {resp.text[:300]}"
            )

        data = resp.json()
        allowed = data.get("allowed") or {}
        bucket_id = allowed.get("bucketId")
        bucket_name = self.settings.b2_bucket_name or allowed.get("bucketName")

        session = _B2AuthSession(
            api_url=data["apiUrl"],
            download_url=data["downloadUrl"],
            s3_api_url=data.get("s3ApiUrl") or (self.settings.b2_endpoint_url or ""),
            authorization_token=data["authorizationToken"],
            account_id=data["accountId"],
            bucket_id=bucket_id,
            bucket_name=bucket_name,
        )

        # If key is account-wide and bucketId wasn't scoped on the key, resolve it by bucket name
        if not session.bucket_id and bucket_name:
            session.bucket_id = self._resolve_bucket_id(session, bucket_name)

        if not session.bucket_id:
            raise DocumentCreationError(
                f"Could not resolve Backblaze B2 bucketId for bucket '{bucket_name}'."
            )

        self._auth = session
        return session

    def _resolve_bucket_id(self, auth: _B2AuthSession, bucket_name: str) -> Optional[str]:
        """Resolve bucketId via b2_list_buckets when using an unrestricted key."""
        url = f"{auth.api_url}/b2api/v2/b2_list_buckets"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                url,
                headers={"Authorization": auth.authorization_token},
                json={"accountId": auth.account_id, "bucketName": bucket_name},
            )
        if resp.status_code != 200:
            raise DocumentCreationError(
                f"Backblaze b2_list_buckets failed (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        buckets = resp.json().get("buckets", [])
        for b in buckets:
            if b.get("bucketName") == bucket_name:
                return b.get("bucketId")
        return None

    def _get_upload_url(self, auth: _B2AuthSession) -> Dict[str, str]:
        """Fetch an upload URL + upload authorization token for the target bucket."""
        url = f"{auth.api_url}/b2api/v2/b2_get_upload_url"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                url,
                headers={"Authorization": auth.authorization_token},
                json={"bucketId": auth.bucket_id},
            )
        if resp.status_code == 401:
            # Refresh auth token once and retry
            auth = self._authorize(force_refresh=True)
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    f"{auth.api_url}/b2api/v2/b2_get_upload_url",
                    headers={"Authorization": auth.authorization_token},
                    json={"bucketId": auth.bucket_id},
                )
        if resp.status_code != 200:
            raise DocumentCreationError(
                f"Backblaze b2_get_upload_url failed (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        return resp.json()

    def upload_text_file(
        self,
        object_key: str,
        content: str,
        file_format: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload text/markdown/json content to Backblaze B2 and return file metadata."""
        fmt = (file_format or self.settings.b2_file_format or "md").strip().lower().lstrip(".")
        content_type = CONTENT_TYPE_MAP.get(fmt, "text/plain; charset=utf-8")
        payload_bytes = content.encode("utf-8")
        sha1_hex = hashlib.sha1(payload_bytes).hexdigest()

        auth = self._authorize()
        upload_cfg = self._get_upload_url(auth)

        headers = {
            "Authorization": upload_cfg["authorizationToken"],
            "X-Bz-File-Name": quote(object_key, safe="/"),
            "Content-Type": content_type,
            "X-Bz-Content-Sha1": sha1_hex,
        }

        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                upload_cfg["uploadUrl"],
                headers=headers,
                content=payload_bytes,
            )

        # Retry once with fresh upload URL if B2 asks for retry (401/503)
        if resp.status_code in (401, 503):
            upload_cfg = self._get_upload_url(auth)
            headers["Authorization"] = upload_cfg["authorizationToken"]
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(
                    upload_cfg["uploadUrl"],
                    headers=headers,
                    content=payload_bytes,
                )

        if resp.status_code != 200:
            raise DocumentCreationError(
                f"Backblaze b2_upload_file failed (HTTP {resp.status_code}): {resp.text[:300]}"
            )

        res_data = resp.json()
        bucket_name = self.settings.b2_bucket_name or auth.bucket_name or ""
        s3_base = (self.settings.b2_endpoint_url or auth.s3_api_url or "").rstrip("/")
        s3_url = f"{s3_base}/{bucket_name}/{object_key}" if s3_base and bucket_name else None
        native_url = f"{auth.download_url}/file/{bucket_name}/{object_key}" if auth.download_url and bucket_name else None

        logger.info(
            f"[Backblaze B2] Uploaded '{object_key}' ({len(payload_bytes)} bytes) | fileId={res_data.get('fileId')}"
        )

        return {
            "file_id": res_data.get("fileId"),
            "file_name": res_data.get("fileName", object_key),
            "bucket_id": res_data.get("bucketId", auth.bucket_id),
            "bucket_name": bucket_name,
            "content_sha1": res_data.get("contentSha1", sha1_hex),
            "content_length": res_data.get("contentLength", len(payload_bytes)),
            "content_type": res_data.get("contentType", content_type),
            "s3_url": s3_url,
            "download_url": native_url,
        }

    def list_files(self, prefix: Optional[str] = None, max_file_count: int = 100) -> List[Dict[str, Any]]:
        """List stored files in the configured Backblaze B2 bucket under an optional prefix."""
        auth = self._authorize()
        url = f"{auth.api_url}/b2api/v2/b2_list_file_names"
        payload: Dict[str, Any] = {
            "bucketId": auth.bucket_id,
            "maxFileCount": max(1, min(max_file_count, 1000)),
        }
        if prefix:
            payload["prefix"] = prefix

        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(
                url,
                headers={"Authorization": auth.authorization_token},
                json=payload,
            )

        if resp.status_code != 200:
            raise DocumentCreationError(
                f"Backblaze b2_list_file_names failed (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        return resp.json().get("files", [])

# Frontend Legacy Google Drive References (Non-Breaking Archive Notes)

The active frontend continues to render Backblaze B2 / storage-status fields via the `/pipeline/overview` `google_drive` compatibility key and `article.google_doc` payload without any live Google Drive dependency.

Legacy Google Drive references in the frontend codebase:
- `frontend/src/api/estdApi.js` — `google_doc` / `google_document_id` / `google_document_url` field mappings
- `frontend/src/components/ArticleCard.jsx` — `article.google_doc` status badge & link
- `frontend/src/components/diagnostics/PipelineInspectorModal.jsx` — `overview.google_drive` diagnostics card (which now receives Backblaze B2 status from the backend)
- `frontend/src/components/SubsystemsPanel.jsx` — `overview.google_drive` subsystem summary

All active frontend `.env` files (`frontend/.env`) contain no Google Drive credentials.

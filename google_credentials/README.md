# Archived Google Drive Credentials & Legacy References

Backblaze B2 is the active storage provider for ESTD Daily Digests (`backend/step8_backblaze_output/`).

This folder archives all legacy Google Drive credentials, folder IDs, and reference files into separate `backend/` and `frontend/` subfolders so the active project stays clean without breaking any existing workflow:

- `backend/credentials/` — `gcp-oauth.keys.json` and `gdrive-server-credentials.json`
- `backend/legacy_gdrive.env` — Commented-out Google Drive OAuth paths and all folder IDs (`ESTD_CONTENT_ROOT_FOLDER_ID`, `TECH_FOLDER_ID`, `ENTERTAINMENT_FOLDER_ID`, `SPORTS_FOLDER_ID`, `DEVELOPMENTS_FOLDER_ID`, `BUSINESS_FINANCE_FOLDER_ID`, etc.)
- `backend/gdrive_settings_reference.py` — Reference copy of `gdrive_settings.py`
- `backend/scripts/` — 16 standalone Google Drive inspection, folder-creation, cleanup, and reconciliation scripts
- `frontend/legacy_gdrive_frontend_notes.md` — Notes on legacy Google Drive UI compatibility fields in `frontend/src/`

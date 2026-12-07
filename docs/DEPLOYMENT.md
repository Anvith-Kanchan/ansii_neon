# Deployment & Production Hardening Guide

## Environment Variables
Set these before production deployment (see `.env.example`):
- `CLAIMLENS_JWT_SECRET`: High-entropy 32+ byte secret key.
- `CLAIMLENS_DATA_DIR`: Persistent volume path for SQLite database and uploaded documents.
- `CLAIMLENS_MAX_UPLOAD_BYTES`: Upload size limit (default 15 MB).
- `LLM_PROVIDER`: `none` (default deterministic), `openai`, or `gemini`.
- `LLM_API_KEY`: Provider API key if AI enrichment is enabled.

## Production Recommendations
1. **Reverse Proxy & TLS**: Run behind Nginx/Caddy/ALB with HTTPS and strict CORS origins.
2. **Database Scaling**: For multi-instance horizontal scaling, migrate `backend/database.py` connection strings from SQLite to PostgreSQL using the same 12-table ANSI SQL schema.
3. **Object Storage**: Store uploaded PDFs in encrypted S3/GCS buckets with server-side KMS encryption.
4. **OCR Worker**: Attach Tesseract or cloud OCR (Document AI / Textract) for documents flagged with `ocr_required = True`.

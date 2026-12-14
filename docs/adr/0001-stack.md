# ADR 0001: Stack

Status: accepted

Python 3.14, FastAPI, uv (`uv.lock`), ruff `select=ALL`, ty, pytest, Docker (non-root), committed `openapi.json`, RFC 9457 errors, mise tasks. Taken from the shared `backend-fastapi` template so every service builds and is checked the same way. Jinja2 renders the login/consent pages server-side with a strict CSP (no inline scripts).

Consequence: dependencies are pinned exactly; the template's SQLAlchemy/Alembic/OpenTelemetry parts are dropped because this service uses Mongo and Redis.

# Plan: Create PostgreSQL Schema with Alembic Migrations

## Summary

Define SQLAlchemy 2.0 async models for the four core tables (users, documents, images, chat_messages) with UUID primary keys, proper foreign keys with CASCADE deletes, and indexed columns for query performance. Configure Alembic with asyncpg for PostgreSQL migrations. Create the initial migration script that produces the complete schema. Wire the DeclarativeBase → models import chain for Alembic autogenerate compatibility.

## User Story

As a developer
I want a defined PostgreSQL schema with migrations
So that user data, documents, images, and chat messages are persistently stored with referential integrity

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend, Database |
| Jira Issue | STORY-02 |

---

## Patterns to Follow

### SQLAlchemy 2.0 Async Model Pattern
```
// SOURCE: backend/app/db/models.py:14-22
id: Mapped[uuid.UUID] = mapped_column(
    UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
)
github_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
created_at: Mapped[datetime] = mapped_column(
    DateTime(timezone=True), server_default=func.now()
)
```

### Foreign Key Pattern
```
// SOURCE: backend/app/db/models.py:41-43
user_id: Mapped[uuid.UUID] = mapped_column(
    UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
)
```

### Relationship Pattern (cascade on parent only)
```
// SOURCE: backend/app/db/models.py:24-26
documents: Mapped[list["Document"]] = relationship(
    "Document", back_populates="user", cascade="all, delete-orphan"
)
```

### DeclarativeBase + Model Discovery Pattern
```
// SOURCE: backend/app/db/__init__.py:1-8
from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass

from app.db import models  # noqa: E402 F401
```

### Async Engine + Session Pattern
```
// SOURCE: backend/app/db/engine.py:5-17
engine = create_async_engine(
    settings.database_url,
    pool_size=10,
    max_overflow=5,
    pool_pre_ping=True,
    echo=settings.app_env == "development",
)

AsyncSessionFactory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)
```

### Alembic Migration Column Pattern
```
// SOURCE: backend/alembic/versions/001_initial_schema.py:34-40
sa.Column(
    "user_id",
    postgresql.UUID(as_uuid=True),
    sa.ForeignKey("users.id", ondelete="CASCADE"),
    nullable=False,
    index=True,
),
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/db/models.py` | CREATE | SQLAlchemy 2.0 async models: User, Document, Image, ChatMessage |
| `backend/app/db/engine.py` | CREATE | Async engine + session factory for PostgreSQL via asyncpg |
| `backend/app/db/__init__.py` | UPDATE | Add models import for Alembic autogenerate discovery |
| `backend/alembic/versions/001_initial_schema.py` | CREATE | Initial migration: 4 tables, all FK constraints, composite index |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create SQLAlchemy 2.0 Async Models

- **File**: `backend/app/db/models.py`
- **Action**: CREATE
- **Implement**:

Define four model classes inheriting from `Base` (imported from `app.db`):

**`User`** (`__tablename__ = "users"`):
- `id`: UUID PK, default `uuid.uuid4`
- `github_id`: String(255), unique, index, NOT NULL
- `email`: String(255), nullable
- `name`: String(255), nullable
- `created_at`: DateTime(timezone=True), server_default=func.now()
- Relationships: `documents` (cascade), `images` (cascade), `chat_messages` (cascade)

**`Document`** (`__tablename__ = "documents"`):
- `id`: UUID PK, default `uuid.uuid4`
- `user_id`: UUID FK → users.id, CASCADE, index, NOT NULL
- `filename`: String(512), NOT NULL
- `page_count`: Integer, NOT NULL
- `status`: String(32), default="queued", NOT NULL
- `minio_path`: String(1024), NOT NULL
- `created_at`: DateTime(timezone=True), server_default=func.now()
- Relationships: `user` (back_populates), `images` (cascade)

**`Image`** (`__tablename__ = "images"`):
- `id`: UUID PK, default `uuid.uuid4`
- `user_id`: UUID FK → users.id, CASCADE, index, NOT NULL
- `doc_id`: UUID FK → documents.id, CASCADE, index, NOT NULL
- `minio_path`: String(1024), NOT NULL
- `caption`: Text, nullable
- `page_number`: Integer, NOT NULL
- `created_at`: DateTime(timezone=True), server_default=func.now()
- Relationships: `user`, `document`

**`ChatMessage`** (`__tablename__ = "chat_messages"`):
- `id`: UUID PK, default `uuid.uuid4`
- `user_id`: UUID FK → users.id, CASCADE, index, NOT NULL
- `role`: String(32), NOT NULL
- `content`: Text, NOT NULL
- `sources_json`: Text, nullable
- `created_at`: DateTime(timezone=True), server_default=func.now()
- Composite index: `ix_chat_messages_user_created` on (user_id, created_at) via `__table_args__`
- Relationships: `user`

Use `Mapped[X]` + `mapped_column()` style. Use `PEP 604 X | None` for nullable fields. Use `from sqlalchemy.dialects.postgresql import UUID`. Use string references for relationship targets (e.g., `"User"`). Apply `cascade="all, delete-orphan"` only on the parent side of each relationship.

- **Mirror**: Not applicable (new file, follows SQLAlchemy 2.0 docs)
- **Validate**: `python3 -m py_compile backend/app/db/models.py`

### Task 2: Create Async Engine and Session Factory

- **File**: `backend/app/db/engine.py`
- **Action**: CREATE
- **Implement**:

Create an async SQLAlchemy engine using `create_async_engine()` with settings from `app.config.settings`. Configure `pool_size=10`, `max_overflow=5`, `pool_pre_ping=True`, and `echo=True` in development mode. Create an `async_sessionmaker` factory (`AsyncSessionFactory`) with `expire_on_commit=False`. Export a `get_session()` async generator for FastAPI `Depends()` usage.

- **Mirror**: Follows standard SQLAlchemy 2.0 async patterns (no existing reference in codebase)
- **Validate**: `python3 -m py_compile backend/app/db/engine.py`

### Task 3: Update db/__init__.py for Alembic Model Discovery

- **File**: `backend/app/db/__init__.py`
- **Action**: UPDATE
- **Implement**:

Append `from app.db import models  # noqa: E402 F401` after the `Base` class definition. The `# noqa: E402` suppresses the "module level import not at top of file" lint error (the import must go after `Base` to avoid circular imports). This import chain ensures that when `alembic/env.py` accesses `Base.metadata`, all model tables are available for autogenerate.

- **Mirror**: `backend/app/db/__init__.py:1-8` (file being edited)
- **Validate**: `python3 -c "import ast; ast.parse(open('backend/app/db/__init__.py').read())"`

### Task 4: Generate Initial Alembic Migration

- **File**: `backend/alembic/versions/001_initial_schema.py`
- **Action**: CREATE
- **Implement**:

Write `upgrade()` that creates tables in dependency order (parents before children): `users` → `documents` → `images` → `chat_messages`, then `ix_chat_messages_user_created` composite index. Write `downgrade()` in reverse order: drop index, then drop tables (chat_messages, images, documents, users).

Use `sa.Column()` core style with `postgresql.UUID(as_uuid=True)` for UUID columns. Use inline `sa.ForeignKey("table.column", ondelete="CASCADE")` for foreign keys. Use `sa.func.now()` as `server_default` for all `created_at` columns. Include `server_default="queued"` for `documents.status`.

Set `revision = "001_initial"`, `down_revision = None` (root migration).

- **Mirror**: `backend/alembic/script.py.mako:15-18` (revision metadata convention)
- **Validate**: `python3 -m py_compile backend/alembic/versions/001_initial_schema.py`

---

## Validation

```bash
# Python syntax check all new files
python3 -m py_compile backend/app/db/models.py
python3 -m py_compile backend/app/db/engine.py
python3 -c "import ast; ast.parse(open('backend/app/db/__init__.py').read())"
python3 -m py_compile backend/alembic/versions/001_initial_schema.py

# Docker build check
docker compose build backend

# Run migrations (requires .env with valid DATABASE_URL)
docker compose run backend alembic upgrade head

# Verify tables exist
docker compose run backend python -c "
from app.db.engine import engine
from sqlalchemy import text
import asyncio
async def check():
    async with engine.connect() as conn:
        result = await conn.execute(text(\"SELECT table_name FROM information_schema.tables WHERE table_schema='public'\"))
        print([row[0] for row in result])
asyncio.run(check())
"
```

---

## Acceptance Criteria

- [ ] `alembic upgrade head` creates all four tables (users, documents, images, chat_messages)
- [ ] All foreign keys enforce referential integrity (documents → users, images → users, images → documents, chat_messages → users)
- [ ] UUID primary keys auto-generated with `uuid.uuid4`
- [ ] `chat_messages` has composite index `ix_chat_messages_user_created` on (user_id, created_at)
- [ ] `ondelete="CASCADE"` on all foreign keys — deleting a user cascades to all related rows
- [ ] `alembic downgrade -1` cleanly removes all tables in correct order
- [ ] `Base.metadata` is populated with all models (autogenerate compatible via `from app.db import models`)
- [ ] Async engine connects to PostgreSQL with `pool_pre_ping` and connection pooling
- [ ] Python syntax checks pass on all new/modified files

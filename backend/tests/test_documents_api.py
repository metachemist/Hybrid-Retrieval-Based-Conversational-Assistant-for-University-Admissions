"""
Document endpoints: who may call them, and what the list returns.

Runs on in-memory SQLite with hand-written tables, because the real schema uses
Postgres-only types (tsvector, pgvector) that SQLite cannot create.
"""
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import documents
from app.core.database import get_db
from app.core.security import require_admin

SCHEMA = [
    "CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT, year INTEGER,"
    " source_path TEXT, ingested_at DATETIME)",
    "CREATE TABLE chunks (id TEXT PRIMARY KEY, doc_id TEXT, content TEXT, embedding TEXT)",
]


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with engine.begin() as conn:
        for ddl in SCHEMA:
            conn.execute(text(ddl))
        for i in range(5):
            conn.execute(
                text("INSERT INTO documents VALUES (:id, :title, 2026, NULL, :at)"),
                {"id": f"d{i}", "title": f"Doc {i}", "at": f"2026-01-0{i + 1} 00:00:00.000000"},
            )
            # Doc 0 has no chunks: it must still be listed, with a count of 0.
            for j in range(i):
                conn.execute(
                    text("INSERT INTO chunks VALUES (:id, :doc, 'text', :embedding)"),
                    {
                        "id": f"c{i}-{j}",
                        "doc": f"d{i}",
                        "embedding": str(np.zeros(768).tolist()),
                    },
                )
    return engine


@pytest.fixture
def app(engine):
    app = FastAPI()
    app.include_router(documents.router, prefix="/api")
    session_factory = sessionmaker(bind=engine)

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    return app


@pytest.fixture
def admin(app):
    app.dependency_overrides[require_admin] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/api/documents"),
        ("GET", "/api/documents/stats"),
        ("GET", "/api/documents/d1"),
        ("DELETE", "/api/documents/d1"),
        ("POST", "/api/documents/d1/reindex"),
    ],
)
def test_requires_login(app, method, path):
    assert TestClient(app).request(method, path).status_code == 401


def test_upload_requires_login(app):
    response = TestClient(app).post("/api/documents/upload", files={"file": ("a.pdf", b"x")})
    assert response.status_code == 401


def test_list_counts_chunks_newest_first(admin):
    body = admin.get("/api/documents").json()
    assert [(d["id"], d["chunk_count"]) for d in body] == [
        ("d4", 4), ("d3", 3), ("d2", 2), ("d1", 1), ("d0", 0),
    ]


def test_list_uses_one_query(admin, engine):
    statements = []
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    admin.get("/api/documents")
    assert len(statements) == 1


def test_pages_cover_every_document_once(admin):
    ids = []
    for skip in (0, 2, 4):
        ids += [d["id"] for d in admin.get(f"/api/documents?skip={skip}&limit=2").json()]
    assert ids == ["d4", "d3", "d2", "d1", "d0"]


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "skip=-1"])
def test_rejects_bad_paging(admin, query):
    assert admin.get(f"/api/documents?{query}").status_code == 422


def test_stats(admin):
    assert admin.get("/api/documents/stats").json() == {
        "total_documents": 5,
        "total_chunks": 10,
        "embedding_dimension": 768,
    }


def test_get_one(admin):
    assert admin.get("/api/documents/d3").json()["chunk_count"] == 3
    assert admin.get("/api/documents/nope").status_code == 404


def test_delete_clears_cached_answers(admin, engine, monkeypatch):
    cleared = []
    monkeypatch.setattr(documents.cache, "clear", lambda: cleared.append(True))
    # The ORM cascade loads every chunk column, which this minimal schema lacks.
    with engine.begin() as conn:
        for column in ("section_header", "page_start", "page_end", "chunk_type",
                       "chunk_order", "created_at", "content_tsv"):
            conn.execute(text(f"ALTER TABLE chunks ADD COLUMN {column}"))
    assert admin.delete("/api/documents/d2").status_code == 200
    assert cleared == [True]

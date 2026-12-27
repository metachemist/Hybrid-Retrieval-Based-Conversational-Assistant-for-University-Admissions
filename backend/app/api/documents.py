"""
Documents API Endpoints

Handles document upload, ingestion, and management.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from sqlalchemy import func
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict
from typing import List, Optional
from datetime import datetime
import os
import uuid

from ..core.database import get_db
from ..core.config import settings
from ..core.security import require_admin
from ..models import Document, Chunk
from ..services.retrieval.pdf_processor import PDFProcessor
from ..services.retrieval.chunking import DocumentChunker
from ..services.retrieval.embeddings import get_embedding_model

router = APIRouter()


class DocumentInfo(BaseModel):
    """Document information response."""
    id: str
    title: str
    year: Optional[int]
    total_pages: int
    chunk_count: int
    ingested_at: datetime

    model_config = ConfigDict(from_attributes=True)


class IngestResponse(BaseModel):
    """Response for document ingestion."""
    document_id: str
    title: str
    chunks_created: int
    status: str


class IngestionStatus(BaseModel):
    """Status of document ingestion."""
    document_id: str
    status: str  # processing, completed, failed
    progress: int  # 0-100
    chunks_processed: int
    error: Optional[str] = None


@router.post("/documents/upload", response_model=IngestResponse)
async def upload_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    year: Optional[int] = Form(None),
    db: Session = Depends(get_db),
    _=Depends(require_admin),
):
    """
    Upload and ingest a PDF document.
    
    Process:
    1. Save uploaded file
    2. Extract text using PyMuPDF
    3. Chunk the text
    4. Generate embeddings
    5. Store in database
    """
    # Validate file type
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")
    
    # Create data directory if not exists
    data_dir = os.path.abspath(settings.UPLOAD_DIR)
    os.makedirs(data_dir, exist_ok=True)

    # Save file
    file_id = str(uuid.uuid4())
    file_path = os.path.join(data_dir, f"{file_id}_{file.filename}")
    
    try:
        with open(file_path, "wb") as f:
            content = await file.read()
            f.write(content)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save file: {str(e)}")
    
    # Process document
    try:
        # Extract text and metadata
        processor = PDFProcessor()
        full_text, metadata = processor.extract(file_path)
        
        # Use provided title or extract from document
        doc_title = title or metadata.title
        
        # Create document record
        document = Document(
            title=doc_title,
            year=year or metadata.year,
            source_path=file_path,
            ingested_at=datetime.utcnow()
        )
        db.add(document)
        db.commit()
        db.refresh(document)
        
        # Chunk the document
        sections = processor.extract_with_sections(file_path)
        chunker = DocumentChunker()
        all_chunks = []
        
        for section in sections:
            chunks = chunker.chunk_text(
                text=section.content,
                section_header=section.section_header,
                page_start=section.page_start,
                page_end=section.page_end,
                chunk_type=section.chunk_type
            )
            all_chunks.extend(chunks)
        
        # Generate embeddings (batched, RETRIEVAL_DOCUMENT task) and store chunks
        embedding_model = get_embedding_model()
        embeddings = embedding_model.encode([c.content for c in all_chunks])

        chunks_to_store = []
        for i, chunk in enumerate(all_chunks):
            chunk_record = Chunk(
                doc_id=document.id,
                content=chunk.content,
                embedding=embeddings[i].tolist(),
                section_header=chunk.section_header,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                chunk_type=chunk.chunk_type,
                chunk_order=i
            )
            chunks_to_store.append(chunk_record)
        
        # Bulk insert chunks
        db.bulk_save_objects(chunks_to_store)
        db.commit()
        
        return IngestResponse(
            document_id=str(document.id),
            title=document.title,
            chunks_created=len(chunks_to_store),
            status="completed"
        )
        
    except Exception as e:
        db.rollback()
        # Clean up file
        if os.path.exists(file_path):
            os.remove(file_path)
        raise HTTPException(status_code=500, detail=f"Processing failed: {str(e)}")


def _documents_with_counts(db: Session):
    """Documents paired with their chunk counts, in a single query.

    Counting per document cost one round trip to Neon each. The outer join
    keeps documents that have no chunks.
    """
    return (
        db.query(Document, func.count(Chunk.id))
        .outerjoin(Chunk, Chunk.doc_id == Document.id)
        .group_by(Document.id)
    )


def _document_info(document: Document, chunk_count: int) -> DocumentInfo:
    return DocumentInfo(
        id=str(document.id),
        title=document.title,
        year=document.year,
        total_pages=0,  # Would need to extract from metadata
        chunk_count=chunk_count,
        ingested_at=document.ingested_at,
    )


# The reads below are sync `def` on purpose: their database calls block, and in
# an `async def` they would stall every other request, chat streams included.

@router.get("/documents", response_model=List[DocumentInfo])
def list_documents(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    _=Depends(require_admin),
):
    """List indexed documents, newest first."""
    rows = (
        _documents_with_counts(db)
        # id breaks ties, so paging never repeats or skips a document
        .order_by(Document.ingested_at.desc(), Document.id)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return [_document_info(document, count) for document, count in rows]


@router.get("/documents/stats")
def get_stats(db: Session = Depends(get_db), _=Depends(require_admin)):
    """Get document and chunk statistics."""
    sample = db.query(Chunk.embedding).filter(Chunk.embedding.isnot(None)).first()

    return {
        "total_documents": db.query(func.count(Document.id)).scalar(),
        "total_chunks": db.query(func.count(Chunk.id)).scalar(),
        "embedding_dimension": len(sample[0]) if sample else 0,
    }


@router.get("/documents/{document_id}", response_model=DocumentInfo)
def get_document(
    document_id: str,
    db: Session = Depends(get_db),
    _=Depends(require_admin),
):
    """Get details of a specific document."""
    row = _documents_with_counts(db).filter(Document.id == document_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return _document_info(*row)


@router.delete("/documents/{document_id}")
async def delete_document(
    document_id: str,
    db: Session = Depends(get_db),
    _=Depends(require_admin),
):
    """
    Delete a document and all its chunks.
    
    Note: This doesn't delete the original PDF file.
    """
    document = db.query(Document).filter(Document.id == document_id).first()
    
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Delete chunks (cascade should handle this, but being explicit)
    db.query(Chunk).filter(Chunk.doc_id == document_id).delete()
    
    # Delete document
    db.delete(document)
    db.commit()
    
    return {"status": "deleted", "document_id": document_id}


@router.post("/documents/{document_id}/reindex")
async def reindex_document(
    document_id: str,
    db: Session = Depends(get_db),
    _=Depends(require_admin),
):
    """
    Re-index a document (re-process chunks and embeddings).
    
    Useful when:
    - Embedding model is updated
    - Chunking strategy changes
    - Document needs refresh
    """
    document = db.query(Document).filter(Document.id == document_id).first()
    
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    
    if not document.source_path or not os.path.exists(document.source_path):
        raise HTTPException(status_code=400, detail="Source file not found")
    
    try:
        # Delete existing chunks
        db.query(Chunk).filter(Chunk.doc_id == document_id).delete()
        
        # Re-process document
        processor = PDFProcessor()
        sections = processor.extract_with_sections(document.source_path)
        chunker = DocumentChunker()
        embedding_model = get_embedding_model()
        
        all_chunks = []
        for section in sections:
            all_chunks.extend(chunker.chunk_text(
                text=section.content,
                section_header=section.section_header,
                page_start=section.page_start,
                page_end=section.page_end,
                chunk_type=section.chunk_type
            ))

        embeddings = embedding_model.encode([c.content for c in all_chunks])
        chunks_to_store = [
            Chunk(
                doc_id=document.id,
                content=chunk.content,
                embedding=embeddings[i].tolist(),
                section_header=chunk.section_header,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                chunk_type=chunk.chunk_type,
                chunk_order=i,
            )
            for i, chunk in enumerate(all_chunks)
        ]

        db.bulk_save_objects(chunks_to_store)
        db.commit()
        
        return {"status": "completed", "chunks_reindexed": len(chunks_to_store)}

    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Re-indexing failed: {str(e)}")

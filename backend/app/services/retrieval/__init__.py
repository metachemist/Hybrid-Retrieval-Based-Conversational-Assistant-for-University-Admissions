"""
Document Processing Module

Handles PDF parsing, text extraction, and chunking for admission documents.
"""
from .chunking import DocumentChunker
from .pdf_processor import PDFProcessor

__all__ = ["PDFProcessor", "DocumentChunker"]

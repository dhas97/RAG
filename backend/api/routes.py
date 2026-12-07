"""HTTP routes for chat and document management."""

import logging
import math

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import JSONResponse, Response
from google.api_core.exceptions import TooManyRequests
from google.rpc.error_details_pb2 import RetryInfo
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .database import get_db
from .models import Document
from .schemas import ChatRequest, DocumentResponse, DocumentStatusResponse
from .services.evaluation import run_rag_evaluation
from .services.llm import chat_with_context
from .services.reranking import rerank_chunks
from .services.retrieval import hybrid_retrieve
from .tasks import ingest_document

logger = logging.getLogger(__name__)
router = APIRouter()
MAX_UPLOAD_SIZE = 100 * 1024 * 1024


@router.post("/chat/")
def chat(payload: ChatRequest, db: Session = Depends(get_db)):
    try:
        candidates = hybrid_retrieve(
            payload.question,
            db,
            top_k=payload.top_k,
            use_query_transform=payload.use_query_transform,
        )
        final_chunks = rerank_chunks(payload.question, candidates, top_k=payload.top_k)
        result = chat_with_context(payload.question, final_chunks)

        response_data = {
            "answer": result["answer"],
            "citations": result["citations"],
            "sources_used": len(final_chunks),
        }
        if payload.evaluate and final_chunks:
            response_data["evaluation"] = run_rag_evaluation(
                payload.question, result["answer"], final_chunks
            )
        return response_data
    except TooManyRequests as error:
        retry_after = 60
        for detail in error.details or ():
            if isinstance(detail, RetryInfo):
                delay = detail.retry_delay
                retry_after = max(1, math.ceil(delay.seconds + delay.nanos / 1_000_000_000))
                break
        return JSONResponse(
            status_code=429,
            content={
                "error": (
                    f"Gemini quota exceeded. Try again in {retry_after} seconds. "
                    "If this continues, check your Gemini project quota and billing."
                ),
                "retry_after": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )
    except Exception as error:
        logger.exception("Chat request failed")
        return JSONResponse(status_code=500, content={"error": str(error)})


@router.get("/documents/", response_model=list[DocumentResponse])
def list_documents(db: Session = Depends(get_db)):
    documents = db.scalars(
        select(Document)
        .options(selectinload(Document.chunks))
        .order_by(Document.created_at.desc())
    ).all()
    return documents


@router.post(
    "/documents/upload/",
    response_model=DocumentResponse,
    status_code=202,
)
def upload_document(file: UploadFile | None = File(default=None), db: Session = Depends(get_db)):
    if file is None or not file.filename:
        return JSONResponse(status_code=400, content={"error": "No file provided."})

    file_name = file.filename
    name_lower = file_name.lower()
    if not name_lower.endswith((".pdf", ".txt")):
        return JSONResponse(
            status_code=400,
            content={"error": "Only PDF and TXT files are supported."},
        )

    file_bytes = file.file.read(MAX_UPLOAD_SIZE + 1)
    if len(file_bytes) > MAX_UPLOAD_SIZE:
        return JSONResponse(
            status_code=400,
            content={"error": "File too large. Max size is 100 MB."},
        )

    document = Document(
        name=file_name,
        file_type="pdf" if name_lower.endswith(".pdf") else "txt",
        status=Document.STATUS_PENDING,
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    ingest_document.delay(document.id, file_bytes.hex(), file_name)
    return document


@router.get("/documents/{document_id}/status/", response_model=DocumentStatusResponse)
def document_status(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None:
        return JSONResponse(status_code=404, content={"error": "Document not found."})
    return document


@router.delete("/documents/{document_id}/", status_code=204)
def delete_document(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None:
        return JSONResponse(status_code=404, content={"error": "Document not found."})
    db.delete(document)
    db.commit()
    return Response(status_code=204)

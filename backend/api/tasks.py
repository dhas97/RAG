"""Celery tasks for document ingestion."""

import time

from api.database import SessionLocal
from api.models import Document, DocumentChunk
from api.services.document_processor import process_uploaded_file
from api.services.embeddings import get_document_embedding
from rag_assistant.celery import app


@app.task(max_retries=0)
def ingest_document(document_id: int, file_bytes_hex: str, file_name: str) -> None:
    with SessionLocal() as db:
        document = db.get(Document, document_id)
        if document is None:
            return

        try:
            document.status = Document.STATUS_PROCESSING
            db.commit()

            file_type, chunks = process_uploaded_file(bytes.fromhex(file_bytes_hex), file_name)
            document.file_type = file_type
            document.chunks_total = len(chunks)
            document.chunks_done = 0
            db.commit()

            pending_chunks = []
            for index, chunk_data in enumerate(chunks):
                pending_chunks.append(
                    DocumentChunk(
                        document_id=document.id,
                        text=chunk_data["child_text"],
                        parent_text=chunk_data["parent_text"],
                        embedding=get_document_embedding(chunk_data["child_text"]),
                        chunk_index=index,
                        page_number=chunk_data.get("page_number"),
                    )
                )
                if len(pending_chunks) >= 50:
                    db.add_all(pending_chunks)
                    document.chunks_done = index + 1
                    db.commit()
                    pending_chunks.clear()

                if (index + 1) % 80 == 0:
                    time.sleep(60)

            db.add_all(pending_chunks)
            document.chunks_done = len(chunks)
            document.status = Document.STATUS_DONE
            db.commit()
        except Exception as error:
            db.rollback()
            failed_document = db.get(Document, document_id)
            if failed_document is not None:
                failed_document.status = Document.STATUS_FAILED
                failed_document.error_message = str(error)
                db.commit()
            raise

"""Extract PDF/TXT files and create LangChain parent-child chunks."""

import io
from collections import defaultdict
from typing import Any

import pdfplumber
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter


CHILD_CHUNK_SIZE = 700
CHILD_CHUNK_OVERLAP = 350
PARENT_CHUNK_SIZE = 1400
PARENT_CHUNK_OVERLAP = 800

_SEPARATORS = ["\n\n", "\n", r"(?<=[.!?])\s+", " "]


def _text_splitter(chunk_size: int, chunk_overlap: int) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=_SEPARATORS,
        is_separator_regex=True,
        add_start_index=True,
    )


_child_splitter = _text_splitter(CHILD_CHUNK_SIZE, CHILD_CHUNK_OVERLAP)
_parent_splitter = _text_splitter(PARENT_CHUNK_SIZE, PARENT_CHUNK_OVERLAP)


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------

def extract_text_from_pdf(file_bytes: bytes) -> list[dict[str, Any]]:
    """Return a list of {text, page} dicts, one per non-empty PDF page."""
    pages = []
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text()
            if text:
                pages.append({"text": text, "page": i})
    return pages


def extract_text_from_txt(file_bytes: bytes) -> list[dict[str, Any]]:
    """Wrap plain text as a single-page list."""
    text = file_bytes.decode("utf-8", errors="replace")
    return [{"text": text, "page": 1}]


# ---------------------------------------------------------------------------
# Semantic parent-child chunking
# ---------------------------------------------------------------------------

def chunk_pages(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Split page Documents with LangChain, retaining page metadata and overlap.

    Returns a list of dicts:
      child_text   — small retrieval unit
      parent_text  — wider generation context containing the child
      page_number  — source page for the child
      chunk_index  — 0-based position in the document
    """
    page_documents = [
        Document(page_content=page_data["text"], metadata={"page": page_data["page"]})
        for page_data in pages
        if page_data["text"].strip()
    ]
    child_documents = _child_splitter.split_documents(page_documents)
    parent_documents = _parent_splitter.split_documents(page_documents)

    parents_by_page: dict[int, list[Document]] = defaultdict(list)
    for parent in parent_documents:
        parents_by_page[parent.metadata["page"]].append(parent)

    chunks = []
    for chunk_idx, child in enumerate(child_documents):
        page_number = child.metadata["page"]
        child_start = child.metadata["start_index"]
        child_end = child_start + len(child.page_content)
        parent = next(
            (
                candidate
                for candidate in parents_by_page[page_number]
                if candidate.metadata["start_index"] <= child_start
                and child_end
                <= candidate.metadata["start_index"] + len(candidate.page_content)
            ),
            None,
        )
        if parent is None:
            raise ValueError(
                f"Could not find parent context for chunk {chunk_idx} on page {page_number}."
            )
        chunks.append({
            "child_text": child.page_content,
            "parent_text": parent.page_content,
            "page_number": page_number,
            "chunk_index": chunk_idx,
        })

    return chunks


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def process_uploaded_file(file_bytes: bytes, file_name: str) -> tuple:
    """
    Extract text and produce parent-child chunks.
    Returns (file_type, list_of_chunk_dicts).
    """
    if file_name.lower().endswith(".pdf"):
        pages = extract_text_from_pdf(file_bytes)
        file_type = "pdf"
    elif file_name.lower().endswith(".txt"):
        pages = extract_text_from_txt(file_bytes)
        file_type = "txt"
    else:
        raise ValueError(f"Unsupported file type: {file_name}")

    chunks = chunk_pages(pages)
    if not chunks:
        raise ValueError("No text could be extracted from the uploaded file.")

    return file_type, chunks


"""
models.py — Database schema for the Advanced RAG assistant.

TWO-LEVEL CHUNK HIERARCHY (parent-child retrieval):
  Child chunks are small (sentence-aware, ~5 sentences) — the retrieval unit.
  Parent chunks are the child's wider surrounding context — sent to the LLM.

VECTOR STORAGE:
  Embeddings are stored as native PostgreSQL vector(768) columns via pgvector.
  This enables HNSW approximate nearest-neighbour indexing and SQL-native
  cosine distance ordering — both required for production-scale retrieval.
"""

from django.db import models
from pgvector.django import VectorField

EMBEDDING_DIM = 768  # must match output_dimensionality in embeddings.py


class Document(models.Model):
    id = models.AutoField(primary_key=True)
    owner = models.ForeignKey("auth.User", null=True, on_delete=models.PROTECT)
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_DONE, "Done"),
        (STATUS_FAILED, "Failed"),
    ]

    name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=50)  # 'pdf' or 'txt'
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    chunks_total = models.IntegerField(default=0)
    chunks_done = models.IntegerField(default=0)
    error_message = models.TextField(blank=True, default="")

    def __str__(self):
        return self.name


class DocumentChunk(models.Model):
    id = models.AutoField(primary_key=True)
    document = models.ForeignKey(
        Document, on_delete=models.CASCADE, related_name="chunks"
    )
    text = models.TextField()  # child chunk — retrieval unit
    parent_text = models.TextField(default="")  # wider window — sent to LLM
    embedding = VectorField(dimensions=EMBEDDING_DIM, null=True)
    chunk_index = models.IntegerField()
    page_number = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ["document", "chunk_index"]


class Access(models.Model):
    digest = models.CharField(primary_key=True, max_length=64)
    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    stamp = models.CharField(max_length=128)
    expires = models.DateTimeField()


class Job(models.Model):
    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    document = models.OneToOneField(Document, null=True, on_delete=models.CASCADE)
    payload = models.BinaryField()
    scope = models.CharField(max_length=64, default="")
    trace = models.CharField(max_length=55)
    due = models.DateTimeField(db_index=True)
    state = models.CharField(max_length=12, default="queued")
    attempts = models.IntegerField(default=0)
    result = models.JSONField(null=True)


class Usage(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.CharField(max_length=64)
    model = models.CharField(max_length=120)
    tokens = models.IntegerField(default=0)
    cost = models.FloatField(default=0)
    outcome = models.CharField(max_length=16, default="reserved")
    ms = models.IntegerField(default=0)


class Memo(models.Model):
    key = models.CharField(primary_key=True, max_length=64)
    scope = models.CharField(max_length=64, db_index=True)
    fingerprint = models.CharField(max_length=64)
    expires = models.DateTimeField(db_index=True)
    answer = models.JSONField(null=True)
    vector = models.JSONField(null=True)

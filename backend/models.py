"""SQLAlchemy mappings shared by the API, worker and administration commands."""

from datetime import UTC, datetime
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, relationship
from pgvector.sqlalchemy import Vector


def now():
    return datetime.now(UTC)


class Timestamp(TypeDecorator):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Base(DeclarativeBase):
    pass


class Invitation(Base):
    __tablename__ = "api_invitation"
    id = Column(Integer, primary_key=True)
    issuer_id = Column(ForeignKey("auth_user.id"), nullable=False)
    digest = Column(String(64), nullable=False, unique=True)
    expires = Column(Timestamp, nullable=False)
    redeemed = Column(Timestamp)
    revoked = Column(Timestamp)


json_value = JSON(none_as_null=True).with_variant(
    JSONB(none_as_null=True), "postgresql"
)
big_id = BigInteger().with_variant(Integer, "sqlite")


class User(Base):
    __tablename__ = "auth_user"
    id = Column(Integer, primary_key=True)
    username = Column(String(150), unique=True, nullable=False)
    password = Column(String(128), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    is_staff = Column(Boolean, nullable=False, default=False)
    is_superuser = Column(Boolean, nullable=False, default=False)
    first_name = Column(String(150), nullable=False, default="")
    last_name = Column(String(150), nullable=False, default="")
    email = Column(String(254), nullable=False, default="")
    date_joined = Column(Timestamp, default=now, nullable=False)
    last_login = Column(Timestamp)


class Document(Base):
    __tablename__ = "api_document"
    id = Column(Integer, primary_key=True)
    owner_id = Column(ForeignKey("auth_user.id"), index=True)
    name = Column(String(255), nullable=False)
    file_type = Column(String(50), nullable=False, default="txt")
    created_at = Column(Timestamp, default=now, nullable=False)
    status = Column(String(20), default="pending", nullable=False)
    chunks_total = Column(Integer, default=0, nullable=False)
    chunks_done = Column(Integer, default=0, nullable=False)
    error_message = Column(Text, default="", nullable=False)


class DocumentChunk(Base):
    __tablename__ = "api_documentchunk"
    id = Column(Integer, primary_key=True)
    document_id = Column(ForeignKey("api_document.id"), nullable=False, index=True)
    document = relationship(Document)
    text = Column(Text, nullable=False)
    parent_text = Column(Text, default="", nullable=False)
    embedding = Column(Vector(768).with_variant(JSON(none_as_null=True), "sqlite"))
    chunk_index = Column(Integer, nullable=False)
    page_number = Column(Integer)
    __table_args__ = (
        Index(
            "documentchunk_embedding_hnsw",
            embedding,
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ).ddl_if(dialect="postgresql"),
    )


class Access(Base):
    __tablename__ = "api_access"
    digest = Column(String(64), primary_key=True)
    owner_id = Column(ForeignKey("auth_user.id"), nullable=False, index=True)
    stamp = Column(String(128), nullable=False)
    expires = Column(Timestamp, nullable=False)


class Job(Base):
    __tablename__ = "api_job"
    id = Column(big_id, primary_key=True)
    owner_id = Column(ForeignKey("auth_user.id"), nullable=False, index=True)
    document_id = Column(ForeignKey("api_document.id"), unique=True)
    payload = Column(LargeBinary, nullable=False)
    scope = Column(String(64), default="", nullable=False)
    trace = Column(String(55), nullable=False)
    due = Column(Timestamp, index=True, nullable=False)
    state = Column(String(12), default="queued", nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    result = Column(json_value)


class Usage(Base):
    __tablename__ = "api_usage"
    id = Column(big_id, primary_key=True)
    at = Column(Timestamp, default=now, index=True, nullable=False)
    actor = Column(String(64), nullable=False)
    model = Column(String(120), nullable=False)
    tokens = Column(Integer, default=0, nullable=False)
    cost = Column(Float, default=0, nullable=False)
    outcome = Column(String(16), default="reserved", nullable=False)
    ms = Column(Integer, default=0, nullable=False)


class Memo(Base):
    __tablename__ = "api_memo"
    key = Column(String(64), primary_key=True)
    scope = Column(String(64), index=True, nullable=False)
    fingerprint = Column(String(64), nullable=False)
    expires = Column(Timestamp, index=True, nullable=False)
    answer = Column(json_value)
    vector = Column(json_value)

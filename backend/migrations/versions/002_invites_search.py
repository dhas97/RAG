"""Single-use invitations and persistent English lexical search."""

import sqlalchemy as sa
from alembic import op

revision = "002_invites_search"
down_revision = "001_baseline"


def upgrade():
    op.create_table(
        "api_invitation",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "issuer_id", sa.Integer, sa.ForeignKey("auth_user.id"), nullable=False
        ),
        sa.Column("digest", sa.String(64), unique=True, nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed", sa.DateTime(timezone=True)),
        sa.Column("revoked", sa.DateTime(timezone=True)),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX chunk_fts_gin ON api_documentchunk USING gin (to_tsvector('english'::regconfig, text))"
        )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.drop_index("chunk_fts_gin", table_name="api_documentchunk")
    op.drop_table("api_invitation")

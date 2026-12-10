"""Add tenant-scoped knowledge content and vector embeddings.

Revision ID: 4f2c9a7d1b60
Revises: d3e2f1a4c6b8
"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision = "4f2c9a7d1b60"
down_revision = "d3e2f1a4c6b8"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column(
        "knowledge_documents",
        sa.Column("embedding_model", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("failure_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("content", sa.Text(), nullable=True),
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("embedding", Vector(384), nullable=True),
    )
    op.create_index(
        "ix_knowledge_chunks_embedding_hnsw",
        "knowledge_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text("embedding IS NOT NULL"),
    )


def downgrade():
    op.drop_index(
        "ix_knowledge_chunks_embedding_hnsw",
        table_name="knowledge_chunks",
    )
    op.drop_column("knowledge_chunks", "embedding")
    op.drop_column("knowledge_chunks", "content")
    op.drop_column("knowledge_documents", "failure_reason")
    op.drop_column("knowledge_documents", "embedding_model")

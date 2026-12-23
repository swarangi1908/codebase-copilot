"""create files, symbols, chunks and edges"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _references(column: str, table: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(
        column, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), nullable=nullable
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("repos", sa.Column("embedding_model", sa.Text(), nullable=True))
    op.create_table(
        "files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _references("repo_id", "repos"),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(20), nullable=False),
        sa.Column("sha", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
    )
    op.create_index("uq_files_repo_id_path", "files", ["repo_id", "path"], unique=True)
    op.create_table(
        "symbols",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _references("file_id", "files"),
        _references("parent_symbol_id", "symbols", nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("docstring", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
    )
    op.create_table(
        "chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _references("file_id", "files"),
        _references("symbol_id", "symbols", nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=True),
        sa.Column("tsv", TSVECTOR(), nullable=False),
    )
    op.create_index(
        "ix_chunks_embedding",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")
    op.create_table(
        "edges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _references("repo_id", "repos"),
        _references("file_id", "files"),
        _references("src_symbol_id", "symbols", nullable=True),
        sa.Column("dst_name", sa.Text(), nullable=False),
        _references("dst_symbol_id", "symbols", nullable=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
    )
    op.create_index("ix_edges_repo_id_dst_name", "edges", ["repo_id", "dst_name"])
    # Foreign keys need their own indexes, or deleting a repo's old index scans whole tables.
    for table, column in (
        ("symbols", "file_id"),
        ("symbols", "parent_symbol_id"),
        ("symbols", "name"),
        ("chunks", "file_id"),
        ("chunks", "symbol_id"),
        ("edges", "file_id"),
        ("edges", "src_symbol_id"),
        ("edges", "dst_symbol_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    for table in ("edges", "chunks", "symbols", "files"):
        op.drop_table(table)
    op.drop_column("repos", "embedding_model")
    op.execute("DROP EXTENSION vector")

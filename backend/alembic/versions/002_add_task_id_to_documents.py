"""Add task_id column to documents

Revision ID: 002_add_task_id
Revises: 001_initial
Create Date: 2025-01-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "002_add_task_id"
down_revision: Union[str, None] = "001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("task_id", sa.String(255), nullable=True))
    op.create_index("ix_documents_task_id", "documents", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_documents_task_id", table_name="documents")
    op.drop_column("documents", "task_id")
"""Add company_admins and company_operational_state tables for Copilot

Revision ID: 0002_copilot_operational_tables
Revises: 0001_initial_schema
Create Date: 2026-12-06 14:05:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_copilot_operational_tables"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "company_admins",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("company_id", sa.String(length=36), nullable=False),
        sa.Column("phone_number", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False, server_default="gerente"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_company_admins_company_id", "company_admins", ["company_id"], unique=False)
    op.create_index("ix_company_admins_phone_number", "company_admins", ["phone_number"], unique=True)

    op.create_table(
        "company_operational_state",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("company_id", sa.String(length=36), nullable=False),
        sa.Column("is_store_open", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("pause_orders_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimated_delivery_time", sa.String(length=50), nullable=True),
        sa.Column("unavailable_items", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("announcements", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_company_operational_state_company_id", "company_operational_state", ["company_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_company_operational_state_company_id", table_name="company_operational_state")
    op.drop_table("company_operational_state")

    op.drop_index("ix_company_admins_phone_number", table_name="company_admins")
    op.drop_index("ix_company_admins_company_id", table_name="company_admins")
    op.drop_table("company_admins")

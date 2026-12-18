"""Force Row-Level Security for table owners on tenant-scoped tables.

Revision ID: 0002_force_rls
Revises: 0001_initial_schema
Create Date: 2026-12-19
"""

from __future__ import annotations

from alembic import op

revision = "0002_force_rls"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE shipments FORCE ROW LEVEL SECURITY;
        ALTER TABLE exceptions FORCE ROW LEVEL SECURITY;
        ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE audit_log NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE exceptions NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE shipments NO FORCE ROW LEVEL SECURITY;
        """
    )

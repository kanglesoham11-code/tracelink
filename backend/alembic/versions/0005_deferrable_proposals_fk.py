"""Make proposals.run_id foreign key deferrable.

Revision ID: 0005_deferrable_proposals_fk
Revises: 0004_deferrable_trace_fk
Create Date: 2026-12-19
"""

from __future__ import annotations

from alembic import op

revision = "0005_deferrable_proposals_fk"
down_revision = "0004_deferrable_trace_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE proposals
          DROP CONSTRAINT IF EXISTS proposals_run_id_fkey,
          ADD CONSTRAINT proposals_run_id_fkey
            FOREIGN KEY (run_id) REFERENCES agent_runs(id)
            DEFERRABLE INITIALLY DEFERRED;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE proposals
          DROP CONSTRAINT IF EXISTS proposals_run_id_fkey,
          ADD CONSTRAINT proposals_run_id_fkey
            FOREIGN KEY (run_id) REFERENCES agent_runs(id);
        """
    )

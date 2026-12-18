"""Make agent_trace_events.run_id foreign key deferrable.

Revision ID: 0004_deferrable_trace_fk
Revises: 0003_deferrable_fks
Create Date: 2026-12-19
"""

from __future__ import annotations

from alembic import op

revision = "0004_deferrable_trace_fk"
down_revision = "0003_deferrable_fks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE agent_trace_events
          DROP CONSTRAINT IF EXISTS agent_trace_events_run_id_fkey,
          ADD CONSTRAINT agent_trace_events_run_id_fkey
            FOREIGN KEY (run_id) REFERENCES agent_runs(id)
            DEFERRABLE INITIALLY DEFERRED;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE agent_trace_events
          DROP CONSTRAINT IF EXISTS agent_trace_events_run_id_fkey,
          ADD CONSTRAINT agent_trace_events_run_id_fkey
            FOREIGN KEY (run_id) REFERENCES agent_runs(id);
        """
    )

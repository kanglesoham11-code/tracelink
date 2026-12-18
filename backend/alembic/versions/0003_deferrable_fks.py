"""Make shipment_id foreign keys on events and aggregations deferrable.

Revision ID: 0003_deferrable_fks
Revises: 0002_force_rls
Create Date: 2026-12-19
"""

from __future__ import annotations

from alembic import op

revision = "0003_deferrable_fks"
down_revision = "0002_force_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE events
          DROP CONSTRAINT IF EXISTS events_shipment_id_fkey,
          ADD CONSTRAINT events_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id)
            DEFERRABLE INITIALLY DEFERRED;

        ALTER TABLE faults
          DROP CONSTRAINT IF EXISTS faults_shipment_id_fkey,
          ADD CONSTRAINT faults_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);

        ALTER TABLE transaction_lines
          DROP CONSTRAINT IF EXISTS transaction_lines_shipment_id_fkey,
          ADD CONSTRAINT transaction_lines_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);

        ALTER TABLE aggregations
          DROP CONSTRAINT IF EXISTS aggregations_shipment_id_fkey,
          ADD CONSTRAINT aggregations_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id)
            DEFERRABLE INITIALLY DEFERRED;

        ALTER TABLE transaction_lines
          DROP CONSTRAINT IF EXISTS transaction_lines_shipment_id_fkey,
          ADD CONSTRAINT transaction_lines_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id)
            DEFERRABLE INITIALLY DEFERRED;

        ALTER TABLE faults
          DROP CONSTRAINT IF EXISTS faults_shipment_id_fkey,
          ADD CONSTRAINT faults_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id)
            DEFERRABLE INITIALLY DEFERRED;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE faults
          DROP CONSTRAINT IF EXISTS faults_shipment_id_fkey,
          ADD CONSTRAINT faults_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);

        ALTER TABLE transaction_lines
          DROP CONSTRAINT IF EXISTS transaction_lines_shipment_id_fkey,
          ADD CONSTRAINT transaction_lines_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);

        ALTER TABLE aggregations
          DROP CONSTRAINT IF EXISTS aggregations_shipment_id_fkey,
          ADD CONSTRAINT aggregations_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);

        ALTER TABLE events
          DROP CONSTRAINT IF EXISTS events_shipment_id_fkey,
          ADD CONSTRAINT events_shipment_id_fkey
            FOREIGN KEY (shipment_id) REFERENCES shipments(id);
        """
    )

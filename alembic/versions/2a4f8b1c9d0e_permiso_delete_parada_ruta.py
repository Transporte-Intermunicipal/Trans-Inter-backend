"""permiso_delete_parada_ruta

Revision ID: 2a4f8b1c9d0e
Revises: 95668379dcaa
Create Date: 2026-12-05 14:20:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "2a4f8b1c9d0e"
down_revision: Union[str, Sequence[str], None] = "95668379dcaa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Concede DELETE sobre parada_ruta al rol trans_inter_app si existe."""
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trans_inter_app') THEN
            GRANT DELETE ON parada_ruta TO trans_inter_app;
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Revoca DELETE sobre parada_ruta al rol trans_inter_app si existe."""
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trans_inter_app') THEN
            REVOKE DELETE ON parada_ruta FROM trans_inter_app;
          END IF;
        END $$;
        """
    )

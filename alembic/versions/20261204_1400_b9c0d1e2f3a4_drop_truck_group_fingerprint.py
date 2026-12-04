"""Drop the truck import group fingerprint; receipts are now added incrementally."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b9c0d1e2f3a4"
down_revision: Union[str, None] = "a8b9c0d1e2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("truck_milk_delivery_import_group", "fingerprint")


def downgrade() -> None:
    op.add_column(
        "truck_milk_delivery_import_group",
        sa.Column("fingerprint", sa.String(64), nullable=False, server_default=""),
    )
    op.alter_column("truck_milk_delivery_import_group", "fingerprint", server_default=None)

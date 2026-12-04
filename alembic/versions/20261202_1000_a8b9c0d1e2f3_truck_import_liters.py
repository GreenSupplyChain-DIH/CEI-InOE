"""Support liter imports and complete vehicle/date provenance."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a8b9c0d1e2f3"
down_revision: Union[str, None] = "f7a8b9c0d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "truck_milk_delivery_import_group",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reception_date", sa.Date(), nullable=False),
        sa.Column("truck_id", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("total_cow_milk_liters", sa.Numeric(12, 2), nullable=False),
        sa.UniqueConstraint("reception_date", "truck_id", name="uq_truck_import_group_date_truck"),
    )
    for column in ("cow_milk_delivered_kg", "total_cow_milk_in_truck_kg",
                   "total_milk_in_truck_kg", "silo_number"):
        op.alter_column("truck_milk_delivery", column, nullable=True)
    for column in ("cow_milk_delivered_liters", "total_cow_milk_in_truck_liters",
                   "total_milk_in_truck_liters"):
        op.add_column("truck_milk_delivery", sa.Column(column, sa.Numeric(12, 2), nullable=True))
    op.add_column("truck_milk_delivery", sa.Column("import_group_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_truck_delivery_import_group", "truck_milk_delivery",
                          "truck_milk_delivery_import_group", ["import_group_id"], ["id"])
    op.create_check_constraint(
        "ck_truck_delivery_quantity_unit", "truck_milk_delivery",
        "(cow_milk_delivered_kg IS NOT NULL AND total_cow_milk_in_truck_kg IS NOT NULL "
        "AND total_milk_in_truck_kg IS NOT NULL AND cow_milk_delivered_liters IS NULL "
        "AND total_cow_milk_in_truck_liters IS NULL AND total_milk_in_truck_liters IS NULL) OR "
        "(cow_milk_delivered_kg IS NULL AND total_cow_milk_in_truck_kg IS NULL "
        "AND total_milk_in_truck_kg IS NULL AND cow_milk_delivered_liters IS NOT NULL "
        "AND total_cow_milk_in_truck_liters IS NOT NULL)",
    )


def downgrade() -> None:
    # Refuse to discard imported liter records when restoring non-null kg columns.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM truck_milk_delivery "
        "WHERE cow_milk_delivered_kg IS NULL OR total_cow_milk_in_truck_kg IS NULL "
        "OR total_milk_in_truck_kg IS NULL OR silo_number IS NULL) "
        "THEN RAISE EXCEPTION 'Cannot downgrade while imported or silo-less deliveries exist'; "
        "END IF; END $$"
    )
    op.drop_constraint("ck_truck_delivery_quantity_unit", "truck_milk_delivery", type_="check")
    op.drop_constraint("fk_truck_delivery_import_group", "truck_milk_delivery", type_="foreignkey")
    for column in ("import_group_id", "total_milk_in_truck_liters",
                   "total_cow_milk_in_truck_liters", "cow_milk_delivered_liters"):
        op.drop_column("truck_milk_delivery", column)
    for column in ("cow_milk_delivered_kg", "total_cow_milk_in_truck_kg",
                   "total_milk_in_truck_kg", "silo_number"):
        op.alter_column("truck_milk_delivery", column, nullable=False)
    op.drop_table("truck_milk_delivery_import_group")

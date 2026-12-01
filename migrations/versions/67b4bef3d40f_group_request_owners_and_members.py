"""group request owners and members

Revision ID: 67b4bef3d40f
Revises: c76de18489a8
Create Date: 2026-11-06 08:57:47.494501

Existing requests named no owners, so each is backfilled with its requester as
the sole requested owner, and each approved one with its requester as the sole
granted owner. An app-owner auto-approval whose group's tags kept the requester
from owning it granted no owner, so its backfilled `resolved_grants` overstates
what it granted.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "67b4bef3d40f"
down_revision = "c76de18489a8"
branch_labels = None
depends_on = None

_EMPTY_GRANTS = '{"owner_user_ids": [], "owner_role_ids": [], "member_user_ids": [], "member_role_ids": []}'


def upgrade():
    with op.batch_alter_table("group_request", schema=None) as batch_op:
        for name in ("requested_grants", "resolved_grants"):
            batch_op.add_column(
                sa.Column(
                    name,
                    sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
                    server_default=_EMPTY_GRANTS,
                    nullable=False,
                )
            )
        batch_op.add_column(sa.Column("requested_membership_ending_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("resolved_membership_ending_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("access_reason", sa.Unicode(length=1024), server_default="", nullable=False))
        batch_op.add_column(
            sa.Column("resolved_access_reason", sa.Unicode(length=1024), server_default="", nullable=False)
        )

    group_request = sa.table(
        "group_request",
        sa.column("requester_user_id"),
        sa.column("status"),
        sa.column("requested_grants"),
        sa.column("resolved_grants"),
    )
    postgres = op.get_bind().dialect.name == "postgresql"
    as_object = sa.func.jsonb_build_object if postgres else sa.func.json_object
    as_array = sa.func.jsonb_build_array if postgres else sa.func.json_array
    requester_owns = as_object(
        "owner_user_ids",
        as_array(group_request.c.requester_user_id),
        "owner_role_ids",
        as_array(),
        "member_user_ids",
        as_array(),
        "member_role_ids",
        as_array(),
    )
    op.execute(group_request.update().values(requested_grants=requester_owns))
    op.execute(
        group_request.update()
        .where(sa.cast(group_request.c.status, sa.String) == "APPROVED")
        .values(resolved_grants=requester_owns)
    )


def downgrade():
    with op.batch_alter_table("group_request", schema=None) as batch_op:
        batch_op.drop_column("resolved_access_reason")
        batch_op.drop_column("access_reason")
        batch_op.drop_column("resolved_membership_ending_at")
        batch_op.drop_column("requested_membership_ending_at")
        batch_op.drop_column("resolved_grants")
        batch_op.drop_column("requested_grants")

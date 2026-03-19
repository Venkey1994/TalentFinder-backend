"""Add internal_support_tickets and internal_ticket_responses tables

Revision ID: add_internal_support_tickets
Revises: add_entity_display_id_system
Create Date: 2026-03-18

Creates per-tenant tables:
  - internal_support_tickets: tickets raised by users to their tenant_admin
  - internal_ticket_responses: threaded responses within a ticket
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


revision: str = 'add_internal_support_tickets'
down_revision: Union[str, None] = 'add_entity_display_id_system'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _process_schema(conn, schema: str) -> None:
    """Create internal ticket tables in a single tenant schema."""

    has_tickets = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'internal_support_tickets')"
    ), {"s": schema}).scalar()

    if not has_tickets:
        conn.execute(text(f"""
            CREATE TABLE "{schema}".internal_support_tickets (
                id               UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_number    VARCHAR(20)  NOT NULL,
                tenant_id        UUID         NOT NULL,
                created_by_id    UUID         NOT NULL,
                created_by_name  VARCHAR(255),
                created_by_email VARCHAR(255),
                assigned_to_id   UUID,
                assigned_to_name VARCHAR(255),
                title            VARCHAR(255) NOT NULL,
                description      TEXT         NOT NULL,
                category         VARCHAR(50)  NOT NULL DEFAULT 'general-inquiry',
                priority         VARCHAR(20)  NOT NULL DEFAULT 'medium',
                status           VARCHAR(20)  NOT NULL DEFAULT 'open',
                created_at       TIMESTAMP WITHOUT TIME ZONE,
                updated_at       TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id),
                UNIQUE (ticket_number)
            )
        """))
        print(f"[MIGRATION] Created {schema}.internal_support_tickets")
    else:
        print(f"[MIGRATION] {schema}.internal_support_tickets already exists, skipping")

    has_responses = conn.execute(text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = :s AND table_name = 'internal_ticket_responses')"
    ), {"s": schema}).scalar()

    if not has_responses:
        conn.execute(text(f"""
            CREATE TABLE "{schema}".internal_ticket_responses (
                id         UUID         NOT NULL DEFAULT gen_random_uuid(),
                ticket_id  UUID         NOT NULL,
                user_id    UUID         NOT NULL,
                user_name  VARCHAR(255),
                user_role  VARCHAR(50),
                message    TEXT         NOT NULL,
                created_at TIMESTAMP WITHOUT TIME ZONE,
                PRIMARY KEY (id),
                CONSTRAINT fk_itr_ticket
                    FOREIGN KEY (ticket_id)
                    REFERENCES "{schema}".internal_support_tickets (id)
                    ON DELETE CASCADE
            )
        """))
        print(f"[MIGRATION] Created {schema}.internal_ticket_responses")
    else:
        print(f"[MIGRATION] {schema}.internal_ticket_responses already exists, skipping")


def upgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    print(f"[MIGRATION] Running add_internal_support_tickets on database: {db_name}")

    if db_name == "talentflow_landlord":
        print("[MIGRATION] Landlord DB detected — skipping")
        return

    if db_name and db_name.startswith("bion_tenant_"):
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, "public")
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] Error processing public schema: {e}")
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'users' "
        "AND table_schema LIKE 'tenant_%' ORDER BY table_schema"
    ))
    schemas = [row[0] for row in result.fetchall()]
    print(f"[MIGRATION] Found {len(schemas)} tenant schemas: {schemas}")

    for schema in schemas:
        savepoint = conn.begin_nested()
        try:
            _process_schema(conn, schema)
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION] Error in schema {schema}: {e}")

    print("[MIGRATION] add_internal_support_tickets complete!")


def downgrade() -> None:
    conn = op.get_bind()
    db_name = conn.execute(text("SELECT current_database()")).scalar()

    def _downgrade_schema(conn, schema):
        conn.execute(text(f'DROP TABLE IF EXISTS "{schema}".internal_ticket_responses'))
        conn.execute(text(f'DROP TABLE IF EXISTS "{schema}".internal_support_tickets'))

    if db_name and db_name.startswith("bion_tenant_"):
        _downgrade_schema(conn, "public")
        return

    result = conn.execute(text(
        "SELECT DISTINCT table_schema FROM information_schema.tables "
        "WHERE table_name = 'internal_support_tickets' ORDER BY table_schema"
    ))
    for row in result.fetchall():
        savepoint = conn.begin_nested()
        try:
            _downgrade_schema(conn, row[0])
            savepoint.commit()
        except Exception as e:
            savepoint.rollback()
            print(f"[MIGRATION DOWNGRADE] Warning for schema {row[0]}: {e}")

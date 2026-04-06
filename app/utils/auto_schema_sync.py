"""
Auto Schema Sync Utility
Automatically synchronizes database schema with SQLAlchemy models.
No manual ALTER TABLE statements needed - just update the model!
"""
from typing import Dict, List, Set, Optional, Any, Tuple
from sqlalchemy import Column, String, Integer, Boolean, Text, DateTime, DECIMAL, Float
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy import text
from sqlalchemy.sql.elements import quoted_name
import logging

logger = logging.getLogger(__name__)


# SQLAlchemy type to PostgreSQL type mapping
TYPE_MAPPING = {
    'UUID': 'UUID',
    'String': 'VARCHAR',
    'VARCHAR': 'VARCHAR',
    'Integer': 'INTEGER',
    'INTEGER': 'INTEGER',
    'BigInteger': 'BIGINT',
    'BIGINT': 'BIGINT',
    'SmallInteger': 'SMALLINT',
    'SMALLINT': 'SMALLINT',
    'Boolean': 'BOOLEAN',
    'BOOLEAN': 'BOOLEAN',
    'Text': 'TEXT',
    'TEXT': 'TEXT',
    'DateTime': 'TIMESTAMP',
    'TIMESTAMP': 'TIMESTAMP',
    'Date': 'DATE',
    'DATE': 'DATE',
    'Time': 'TIME',
    'TIME': 'TIME',
    'Float': 'DOUBLE PRECISION',
    'FLOAT': 'DOUBLE PRECISION',
    'Numeric': 'DECIMAL',
    'DECIMAL': 'DECIMAL',
    'JSONB': 'JSONB',
    'JSON': 'JSONB',
    'LargeBinary': 'BYTEA',
    'BYTEA': 'BYTEA',
    'ARRAY': 'ARRAY',
    'Enum': 'TEXT',
    'ENUM': 'TEXT',
}


def get_postgres_type(column: Column) -> str:
    """
    Convert SQLAlchemy column type to PostgreSQL type string.
    """
    col_type = column.type
    type_name = col_type.__class__.__name__

    # Handle special types
    if type_name == 'UUID':
        return 'UUID'
    elif type_name == 'JSONB':
        return 'JSONB'
    elif type_name == 'JSON':
        return 'JSONB'
    elif type_name in ('String', 'VARCHAR'):
        length = getattr(col_type, 'length', None)
        if length:
            return f'VARCHAR({length})'
        return 'VARCHAR(255)'
    elif type_name in ('DECIMAL', 'Numeric'):
        precision = getattr(col_type, 'precision', 12)
        scale = getattr(col_type, 'scale', 2)
        return f'DECIMAL({precision}, {scale})'
    elif type_name in TYPE_MAPPING:
        return TYPE_MAPPING[type_name]
    else:
        # Default fallback
        logger.warning(f"Unknown type {type_name}, defaulting to TEXT")
        return 'TEXT'


def get_column_default(column: Column) -> Optional[str]:
    """
    Get the default value for a column in SQL format.
    """
    if column.default is None:
        return None

    default = column.default

    # Handle scalar defaults
    if hasattr(default, 'arg'):
        arg = default.arg
        if arg is None:
            return None
        if callable(arg):
            # Skip callable defaults (like uuid.uuid4)
            return None
        if isinstance(arg, bool):
            return 'TRUE' if arg else 'FALSE'
        if isinstance(arg, (int, float)):
            return str(arg)
        if isinstance(arg, str):
            return f"'{arg}'"
        if isinstance(arg, (list, dict)):
            import json
            return f"'{json.dumps(arg)}'::jsonb"

    return None


def extract_model_columns(model_class) -> Dict[str, Dict[str, Any]]:
    """
    Extract column definitions from a SQLAlchemy model class.

    Returns:
        Dict mapping column names to their properties:
        {
            'column_name': {
                'type': 'VARCHAR(255)',
                'nullable': True,
                'default': "'default_value'",
            }
        }
    """
    columns = {}

    # Get columns from the model's table
    if hasattr(model_class, '__table__'):
        for column in model_class.__table__.columns:
            col_info = {
                'type': get_postgres_type(column),
                'nullable': column.nullable if column.nullable is not None else True,
                'default': get_column_default(column),
                'primary_key': column.primary_key,
            }
            columns[column.name] = col_info

    return columns


async def get_existing_columns(
    conn: AsyncConnection,
    table_name: str,
    schema_name: Optional[str] = None
) -> Set[str]:
    """
    Get list of existing columns in a database table.
    """
    if schema_name:
        query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = :schema AND table_name = :table
        """)
        result = await conn.execute(query, {"schema": schema_name, "table": table_name})
    else:
        query = text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = :table AND table_schema = 'public'
        """)
        result = await conn.execute(query, {"table": table_name})

    return {row[0] for row in result.fetchall()}


async def table_exists(
    conn: AsyncConnection,
    table_name: str,
    schema_name: Optional[str] = None
) -> bool:
    """
    Check if a table exists in the database.
    """
    if schema_name:
        query = text("""
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = :schema AND table_name = :table
        """)
        result = await conn.execute(query, {"schema": schema_name, "table": table_name})
    else:
        query = text("""
            SELECT 1 FROM information_schema.tables
            WHERE table_name = :table AND table_schema = 'public'
        """)
        result = await conn.execute(query, {"table": table_name})

    return result.fetchone() is not None


def generate_alter_statement(
    table_name: str,
    column_name: str,
    column_info: Dict[str, Any],
    schema_name: Optional[str] = None
) -> str:
    """
    Generate ALTER TABLE ADD COLUMN statement.
    """
    full_table = f'"{schema_name}".{table_name}' if schema_name else table_name

    col_type = column_info['type']
    nullable = column_info.get('nullable', True)
    default = column_info.get('default')

    quoted_col = f'"{column_name}"' if isinstance(column_name, quoted_name) and column_name.quote else column_name
    sql = f"ALTER TABLE {full_table} ADD COLUMN IF NOT EXISTS {quoted_col} {col_type}"

    if default is not None:
        sql += f" DEFAULT {default}"

    return sql


def generate_create_table_sql(
    model_class,
    schema_name: Optional[str] = None
) -> str:
    """
    Generate CREATE TABLE SQL statement from SQLAlchemy model.

    Args:
        model_class: SQLAlchemy model class
        schema_name: Optional schema name for SCHEMA isolation

    Returns:
        CREATE TABLE IF NOT EXISTS SQL statement
    """
    table_name = model_class.__tablename__
    full_table = f'"{schema_name}".{table_name}' if schema_name else table_name

    columns = []
    primary_keys = []
    unique_columns = []

    # Extract columns from model
    if hasattr(model_class, '__table__'):
        for column in model_class.__table__.columns:
            raw_name = column.name
            col_name = f'"{raw_name}"' if isinstance(raw_name, quoted_name) and raw_name.quote else raw_name
            col_type = get_postgres_type(column)

            # Build column definition
            col_def = f"{col_name} {col_type}"

            # Handle primary key
            if column.primary_key:
                primary_keys.append(col_name)
                # Add default for UUID primary keys
                if col_type == 'UUID':
                    col_def += " DEFAULT gen_random_uuid()"
                elif col_type == 'INTEGER' and len(primary_keys) == 1:
                    # SERIAL for integer PKs
                    col_def = f"{col_name} SERIAL"

            # Handle NOT NULL
            if not column.nullable and not column.primary_key:
                col_def += " NOT NULL"

            # Handle UNIQUE constraint (but skip if it's the primary key)
            if column.unique and not column.primary_key:
                unique_columns.append(col_name)

            # Handle defaults (skip for primary keys and callables)
            if not column.primary_key:
                default = get_column_default(column)
                if default is not None:
                    col_def += f" DEFAULT {default}"
                elif col_type == 'TIMESTAMP' and col_name in ('created_at', 'updated_at'):
                    col_def += " DEFAULT CURRENT_TIMESTAMP"

            columns.append(col_def)

    # Build CREATE TABLE statement
    sql_parts = [f"CREATE TABLE IF NOT EXISTS {full_table} ("]
    sql_parts.append("    " + ",\n    ".join(columns))

    # Add primary key constraint
    if primary_keys:
        sql_parts.append(f",\n    PRIMARY KEY ({', '.join(primary_keys)})")

    # Add unique constraints
    for unique_col in unique_columns:
        sql_parts.append(f",\n    UNIQUE ({unique_col})")

    sql_parts.append("\n)")

    return "".join(sql_parts)


async def create_table_from_model(
    conn: AsyncConnection,
    model_class,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Optional[str]:
    """
    Create a table from SQLAlchemy model if it doesn't exist.

    Args:
        conn: Database connection
        model_class: SQLAlchemy model class
        schema_name: Optional schema name for SCHEMA isolation
        dry_run: If True, only return SQL without executing

    Returns:
        CREATE TABLE SQL if table was created, None otherwise
    """
    table_name = model_class.__tablename__

    # Check if table already exists
    if await table_exists(conn, table_name, schema_name):
        return None

    # Generate CREATE TABLE SQL
    create_sql = generate_create_table_sql(model_class, schema_name)

    if not dry_run:
        sp = f"sp_create_{table_name}"
        try:
            await conn.execute(text(f"SAVEPOINT {sp}"))
            await conn.execute(text(create_sql))
            await conn.execute(text(f"RELEASE SAVEPOINT {sp}"))
            logger.info(f"[AUTO-SYNC] Created table: {table_name}")
        except Exception as e:
            # Roll back to savepoint so the transaction stays usable for subsequent tables
            try:
                await conn.execute(text(f"ROLLBACK TO SAVEPOINT {sp}"))
            except Exception:
                pass
            logger.warning(f"[AUTO-SYNC] Warning: CREATE TABLE failed (non-fatal): {e}")
            logger.debug(f"[AUTO-SYNC] Failed SQL: {create_sql}")
            return None

    return create_sql


async def sync_model_to_database(
    conn: AsyncConnection,
    model_class,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, Any]:
    """
    Sync a SQLAlchemy model to the database, creating table if missing and adding any missing columns.

    Args:
        conn: Database connection
        model_class: SQLAlchemy model class
        schema_name: Optional schema name for multi-tenant
        dry_run: If True, only return SQL statements without executing

    Returns:
        Dict with sync results:
        {
            'table_created': True/False,
            'create_sql': 'CREATE TABLE ...' or None,
            'columns_added': ['col1', 'col2'],
            'alter_statements': ['ALTER ...', 'ALTER ...']
        }
    """
    table_name = model_class.__tablename__
    result = {
        'table_created': False,
        'create_sql': None,
        'columns_added': [],
        'alter_statements': []
    }

    # Check if table exists - if not, CREATE it
    if not await table_exists(conn, table_name, schema_name):
        create_sql = await create_table_from_model(conn, model_class, schema_name, dry_run)
        if create_sql:
            result['table_created'] = True
            result['create_sql'] = create_sql
            # Table just created with all columns, no need to add columns
            return result
        else:
            # Failed to create table
            return result

    # Table exists - check for missing columns
    model_columns = extract_model_columns(model_class)
    existing_columns = await get_existing_columns(conn, table_name, schema_name)

    # Find missing columns (excluding primary keys - they should exist)
    missing_columns = set(model_columns.keys()) - existing_columns

    # Generate and execute ALTER statements
    for col_name in missing_columns:
        col_info = model_columns[col_name]

        # Skip primary keys
        if col_info.get('primary_key'):
            continue

        stmt = generate_alter_statement(table_name, col_name, col_info, schema_name)
        result['alter_statements'].append(stmt)

        if not dry_run:
            sp = f"sp_alter_{table_name}_{col_name}"
            try:
                await conn.execute(text(f"SAVEPOINT {sp}"))
                await conn.execute(text(stmt))
                await conn.execute(text(f"RELEASE SAVEPOINT {sp}"))
                result['columns_added'].append(col_name)
                logger.info(f"[AUTO-SYNC] Added column: {table_name}.{col_name}")
            except Exception as e:
                try:
                    await conn.execute(text(f"ROLLBACK TO SAVEPOINT {sp}"))
                except Exception:
                    pass
                logger.warning(f"[AUTO-SYNC] Failed to add {table_name}.{col_name}: {e}")

    return result


async def sync_all_models(
    conn: AsyncConnection,
    models: List,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, Any]:
    """
    Sync all provided models to the database - creates missing tables and adds missing columns.

    Args:
        conn: Database connection
        models: List of SQLAlchemy model classes
        schema_name: Optional schema name for multi-tenant
        dry_run: If True, only return SQL statements without executing

    Returns:
        Dict with sync results:
        {
            'tables_created': ['table1', 'table2'],
            'columns_added': {'table1': ['col1'], 'table2': ['col2']},
            'total_tables_created': 2,
            'total_columns_added': 2
        }
    """
    results = {
        'tables_created': [],
        'columns_added': {},
        'total_tables_created': 0,
        'total_columns_added': 0
    }

    if not dry_run:
        # Ensure gen_random_uuid() is available (built-in on PG13+; requires pgcrypto on older versions)
        try:
            await conn.execute(text(
                "DO $$ BEGIN CREATE EXTENSION IF NOT EXISTS pgcrypto; "
                "EXCEPTION WHEN OTHERS THEN NULL; END $$"
            ))
        except Exception:
            pass

    for model in models:
        if not hasattr(model, '__tablename__'):
            continue

        table_name = model.__tablename__
        sync_result = await sync_model_to_database(conn, model, schema_name, dry_run)

        if sync_result['table_created']:
            results['tables_created'].append(table_name)
            results['total_tables_created'] += 1

        if sync_result['columns_added']:
            results['columns_added'][table_name] = sync_result['columns_added']
            results['total_columns_added'] += len(sync_result['columns_added'])

    return results


def get_tenant_models():
    """
    Get list of SQLAlchemy models that belong to tenant databases.
    These are the models whose schemas need to be synced per-tenant.
    """
    # Import models here to avoid circular imports
    from app.models.job_description import JobDescription, JDLocation, JDVersion
    from app.models.resume import Resume, Folder, ResumeUploadBatch, ResumeUploadItem, ResumeUploadAttempt
    from app.models.resume_score import ResumeScore, BulkScoringJob, BulkScoringItem, ResumeScoreDetail
    from app.models.assessment import (
        Assessment, AssessmentInvitation, AssessmentAttempt,
        AssessmentQuizAns, AssessmentResult, ProctoringSettings, ProctoringEvent
    )
    from app.models.company_settings import CompanySettings, BillingTransaction
    from app.models.audit import AuditLog, AuditModificationAttempt, AuditCorrection, ComplianceMetadata
    from app.models.unit_pool import (
        TenantUnitPool, UnitConsumptionLog, UnitAdjustmentLog, UnitPoolSummary,
        ManualRefundLog, UnitAddon
    )
    from app.models.master_data import MasterExperienceLevel, MasterEducationLevel, MasterIndustryType
    from app.models.team import Team, TeamMembershipHistory
    from app.models.user import User, UserSession
    from app.models.tenant_user import TenantUser  # Note: TenantUserRole is an Enum, not a model
    from app.models.ai_talent_match import AITalentMatchSession, AITalentMatchResult
    from app.models.ai_interview import AIInterviewSession, AIInterviewInvitation, AIInterviewVersionHistory, AIInterviewSettings
    from app.models.agreement import TenantAgreementLog, AgreementAuditLog, AgreementVersion
    from app.models.consent import CandidateConsentLog, ConsentAuditLog
    from app.models.scoring_batch import ScoringBatch, ScoringBatchItem
    from app.models.support_ticket import SupportTicket, TicketResponse, TicketAttachment
    from app.models.notification import Notification
    from app.models.chat import ChatChannel, ChatChannelMember, ChatMessage, ChatMessageReaction
    from app.models.api_key import ApiKey
    from app.models.user_settings import UserSettings
    from app.models.integration import Integration
    from app.models.activity_log import ActivityLog
    from app.models.user_column_preference import UserColumnPreference
    from app.models.internal_ticket import InternalSupportTicket, InternalTicketResponse
    from app.models.assessment import AssessmentVersionHistory
    from app.models.rbac import Permission, Role, RolePermission, UserRole

    return [
        # Core tenant models
        User,
        UserSession,
        TenantUser,
        CompanySettings,
        BillingTransaction,

        # Job descriptions
        JobDescription,
        JDLocation,
        JDVersion,

        # Resumes
        Resume,
        Folder,
        ResumeUploadBatch,
        ResumeUploadItem,
        ResumeUploadAttempt,
        ResumeScore,
        ResumeScoreDetail,
        BulkScoringJob,
        BulkScoringItem,
        ScoringBatch,
        ScoringBatchItem,

        # AI Talent Match
        AITalentMatchSession,
        AITalentMatchResult,

        # AI Interview
        AIInterviewSession,
        AIInterviewInvitation,
        AIInterviewVersionHistory,
        AIInterviewSettings,

        # Assessments
        Assessment,
        AssessmentInvitation,
        AssessmentAttempt,
        AssessmentQuizAns,
        AssessmentResult,
        ProctoringSettings,
        ProctoringEvent,

        # Unit Pool
        TenantUnitPool,
        UnitConsumptionLog,
        UnitAdjustmentLog,
        UnitPoolSummary,
        ManualRefundLog,
        UnitAddon,

        # Audit & Compliance
        AuditLog,
        AuditModificationAttempt,
        AuditCorrection,
        ComplianceMetadata,

        # Master Data
        MasterExperienceLevel,
        MasterEducationLevel,
        MasterIndustryType,

        # Team
        Team,
        TeamMembershipHistory,

        # Agreement & Consent
        TenantAgreementLog,
        AgreementAuditLog,
        AgreementVersion,
        CandidateConsentLog,
        ConsentAuditLog,

        # Support Tickets
        SupportTicket,
        TicketResponse,
        TicketAttachment,

        # Notifications
        Notification,

        # Chat
        ChatChannel,
        ChatChannelMember,
        ChatMessage,
        ChatMessageReaction,

        # API Keys & Settings
        ApiKey,
        UserSettings,

        # Integrations
        Integration,

        # Activity Log
        ActivityLog,

        # User Preferences
        UserColumnPreference,

        # Internal Tickets
        InternalSupportTicket,
        InternalTicketResponse,

        # Assessment Version History
        AssessmentVersionHistory,

        # RBAC
        Permission,
        Role,
        RolePermission,
        UserRole,
    ]


async def auto_sync_tenant_schema(
    conn: AsyncConnection,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, Any]:
    """
    Main function to auto-sync tenant database schema with models.
    Creates missing tables and adds missing columns automatically.
    Call this during tenant connection/migration.

    Args:
        conn: Database connection
        schema_name: Optional schema name for SCHEMA isolation
        dry_run: If True, return what would be done without executing

    Returns:
        Dict with sync results:
        {
            'success': True/False,
            'tables_created': ['table1', 'table2'],
            'columns_added': {'table1': ['col1']},
            'total_tables_created': 2,
            'total_columns_added': 1,
            'errors': []
        }
    """
    models = get_tenant_models()
    errors = []

    try:
        results = await sync_all_models(conn, models, schema_name, dry_run)

        tables_created = results['total_tables_created']
        columns_added = results['total_columns_added']

        if tables_created > 0:
            action = "Would create" if dry_run else "Created"
            logger.info(f"[AUTO-SYNC] {action} {tables_created} tables: {results['tables_created']}")

        if columns_added > 0:
            action = "Would add" if dry_run else "Added"
            logger.info(f"[AUTO-SYNC] {action} {columns_added} columns across tables")

        return {
            'success': True,
            'tables_created': results['tables_created'],
            'columns_added': results['columns_added'],
            'total_tables_created': tables_created,
            'total_columns_added': columns_added,
            # Keep backward compatibility
            'synced_tables': list(results['columns_added'].keys()),
            'errors': errors,
        }

    except Exception as e:
        logger.error(f"[AUTO-SYNC] Error during schema sync: {e}")
        errors.append(str(e))
        return {
            'success': False,
            'tables_created': [],
            'columns_added': {},
            'total_tables_created': 0,
            'total_columns_added': 0,
            'synced_tables': [],
            'errors': errors,
        }

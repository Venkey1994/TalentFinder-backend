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

    sql = f"ALTER TABLE {full_table} ADD COLUMN IF NOT EXISTS {column_name} {col_type}"

    if default is not None:
        sql += f" DEFAULT {default}"

    return sql


async def sync_model_to_database(
    conn: AsyncConnection,
    model_class,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> List[str]:
    """
    Sync a SQLAlchemy model to the database, adding any missing columns.

    Args:
        conn: Database connection
        model_class: SQLAlchemy model class
        schema_name: Optional schema name for multi-tenant
        dry_run: If True, only return SQL statements without executing

    Returns:
        List of ALTER TABLE statements executed (or would be executed in dry_run)
    """
    table_name = model_class.__tablename__

    # Check if table exists
    if not await table_exists(conn, table_name, schema_name):
        logger.debug(f"Table {table_name} does not exist, skipping column sync")
        return []

    # Get model columns and existing columns
    model_columns = extract_model_columns(model_class)
    existing_columns = await get_existing_columns(conn, table_name, schema_name)

    # Find missing columns (excluding primary keys - they should exist)
    missing_columns = set(model_columns.keys()) - existing_columns

    # Generate and execute ALTER statements
    statements = []
    for col_name in missing_columns:
        col_info = model_columns[col_name]

        # Skip primary keys
        if col_info.get('primary_key'):
            continue

        stmt = generate_alter_statement(table_name, col_name, col_info, schema_name)
        statements.append(stmt)

        if not dry_run:
            try:
                await conn.execute(text(stmt))
                logger.info(f"[AUTO-SYNC] Added column: {table_name}.{col_name}")
            except Exception as e:
                logger.warning(f"[AUTO-SYNC] Failed to add {table_name}.{col_name}: {e}")

    return statements


async def sync_all_models(
    conn: AsyncConnection,
    models: List,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, List[str]]:
    """
    Sync all provided models to the database.

    Args:
        conn: Database connection
        models: List of SQLAlchemy model classes
        schema_name: Optional schema name for multi-tenant
        dry_run: If True, only return SQL statements without executing

    Returns:
        Dict mapping table names to lists of ALTER statements
    """
    results = {}

    for model in models:
        table_name = model.__tablename__
        statements = await sync_model_to_database(conn, model, schema_name, dry_run)
        if statements:
            results[table_name] = statements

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
    from app.models.agreement import TenantAgreementLog, AgreementAuditLog, AgreementVersion
    from app.models.consent import CandidateConsentLog, ConsentAuditLog
    from app.models.scoring_batch import ScoringBatch, ScoringBatchItem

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
    ]


async def auto_sync_tenant_schema(
    conn: AsyncConnection,
    schema_name: Optional[str] = None,
    dry_run: bool = False
) -> Dict[str, Any]:
    """
    Main function to auto-sync tenant database schema with models.
    Call this during tenant connection/migration.

    Args:
        conn: Database connection
        schema_name: Optional schema name for SCHEMA isolation
        dry_run: If True, return what would be done without executing

    Returns:
        Dict with sync results:
        {
            'synced_tables': ['table1', 'table2'],
            'columns_added': 5,
            'statements': {'table1': ['ALTER ...', 'ALTER ...']},
            'errors': []
        }
    """
    models = get_tenant_models()
    errors = []

    try:
        results = await sync_all_models(conn, models, schema_name, dry_run)

        columns_added = sum(len(stmts) for stmts in results.values())

        if columns_added > 0:
            action = "Would add" if dry_run else "Added"
            logger.info(f"[AUTO-SYNC] {action} {columns_added} columns across {len(results)} tables")

        return {
            'success': True,
            'synced_tables': list(results.keys()),
            'columns_added': columns_added,
            'statements': results,
            'errors': errors,
        }

    except Exception as e:
        logger.error(f"[AUTO-SYNC] Error during schema sync: {e}")
        errors.append(str(e))
        return {
            'success': False,
            'synced_tables': [],
            'columns_added': 0,
            'statements': {},
            'errors': errors,
        }

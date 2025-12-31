"""
Database Connection and Session Management
"""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool
from app.config import settings

# Create async engine
engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    poolclass=NullPool,
)

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Base class for models
Base = declarative_base()


async def get_db() -> AsyncSession:
    """
    Dependency to get database session
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    """
    Initialize database (create tables)
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

        # Fix ENUM columns - convert to VARCHAR if they exist as ENUM
        try:
            from sqlalchemy import text
            # Convert tenantstatus ENUM to VARCHAR if it exists
            await conn.execute(text("""
                DO $$
                BEGIN
                    -- Check if column is ENUM type and convert to VARCHAR
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'tenants' AND column_name = 'status'
                        AND udt_name = 'tenantstatus'
                    ) THEN
                        ALTER TABLE tenants ALTER COLUMN status TYPE VARCHAR(50) USING status::text;
                    END IF;
                END $$;
            """))
            print("[MIGRATION] Checked/fixed tenants.status column type")
        except Exception as e:
            print(f"[MIGRATION] Warning during ENUM fix: {e}")

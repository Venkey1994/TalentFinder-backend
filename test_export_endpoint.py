"""
Quick test script to debug the export endpoint issue
"""
import asyncio
import sys
from uuid import UUID
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

# Add the app directory to the path
sys.path.insert(0, '/home/xmedia-tower/Documents/Talentflow/talentflow-data-plane-backend')

from app.services.assessment import AssessmentService

async def test_export():
    # Create async engine (update with your actual database URL)
    DATABASE_URL = "postgresql+asyncpg://postgres:postgres@localhost:5433/talentflow_tenant_db"
    
    engine = create_async_engine(DATABASE_URL, echo=True)
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    
    async with async_session() as session:
        service = AssessmentService(session)
        
        # Test with the assessment ID from the error
        assessment_id = UUID("d7256ef6-2fde-49be-9e34-11ef936656ac")
        # You'll need to get the tenant_id - for now using a placeholder
        tenant_id = UUID("00000000-0000-0000-0000-000000000000")  # Replace with actual tenant_id
        
        try:
            content_type, data = await service.export_results(
                assessment_id=assessment_id,
                tenant_id=tenant_id,
                format="excel",
                include_details=False,
                enabled_columns=['candidate', 'email', 'jdTitle', 'phone', 'inviteSource', 'techScore', 'codingScore', 'status', 'completed', 'duration'],
                sort_by='date',
                sort_order='desc',
            )
            
            if data:
                print(f"✅ Export successful! Content type: {content_type}, Data size: {len(data)} bytes")
            else:
                print("❌ Export returned None")
                
        except Exception as e:
            print(f"❌ Error during export: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_export())

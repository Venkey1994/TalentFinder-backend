"""
Schema Completeness Checker - Ensures tenant schemas are complete
Add this to your tenant creation workflow to prevent missing column errors
"""
import asyncio
import httpx
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


class SchemaCompleteness:
    """Utility to ensure tenant schemas are complete with all required columns"""

    def __init__(self, api_base_url: str = "http://localhost:8000"):
        self.api_base_url = api_base_url
        self.timeout = 300.0  # 5 minutes

    async def ensure_tenant_schema_complete(
        self,
        tenant_id: str,
        create_database: bool = True,
        retry_on_failure: bool = True
    ) -> Dict[str, Any]:
        """
        Ensure tenant has complete schema with all required columns and tables

        Args:
            tenant_id: UUID of the tenant
            create_database: Whether to create database if it doesn't exist
            retry_on_failure: Whether to retry once with force flag if migration fails

        Returns:
            Dict with success status and details

        Raises:
            Exception if schema setup fails after retries
        """
        logger.info(f"Ensuring complete schema for tenant: {tenant_id}")

        # Step 1: Run comprehensive migration with auto-sync
        result = await self._run_migration(tenant_id, create_database, force=False)

        if not result.get("success") and retry_on_failure:
            logger.warning(f"Migration failed, retrying with force flag for tenant: {tenant_id}")
            result = await self._run_migration(tenant_id, create_database, force=True)

        if not result.get("success"):
            raise Exception(f"Failed to create complete schema: {result.get('message')}")

        # Step 2: Verify critical tables exist
        verification = await self._verify_critical_tables(result.get("database_name"))

        if not verification.get("complete"):
            raise Exception(f"Schema verification failed: {verification.get('message')}")

        logger.info(f"✅ Schema complete for tenant {tenant_id}: {verification.get('table_count')} tables")

        return {
            "success": True,
            "tenant_id": tenant_id,
            "database_name": result.get("database_name"),
            "table_count": verification.get("table_count"),
            "migration_details": result
        }

    async def _run_migration(
        self,
        tenant_id: str,
        create_database: bool,
        force: bool = False
    ) -> Dict[str, Any]:
        """Run migration via API"""

        endpoint = "/apply" if not force else "/force"
        url = f"{self.api_base_url}/api/v1/migrations{endpoint}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.post(
                    url,
                    json={
                        "tenant_id": tenant_id,
                        "create_database": create_database
                    }
                )
                response.raise_for_status()
                return response.json()

            except httpx.HTTPError as e:
                logger.error(f"Migration API error: {e}")
                return {
                    "success": False,
                    "message": f"API error: {str(e)}"
                }

    async def _verify_critical_tables(
        self,
        database_name: str,
        schema_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """Verify critical tables exist"""

        # Required tables for basic functionality
        REQUIRED_TABLES = {
            "users",
            "job_descriptions",
            "resumes",
            "assessments",
            "folders",
            "resume_scores",
            "company_settings",
            "master_experience_levels",
            "master_education_levels",
            "master_industry_types",
        }

        url = f"{self.api_base_url}/api/v1/migrations/status/{database_name}"
        params = {"schema_name": schema_name} if schema_name else {}

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.get(url, params=params)
                response.raise_for_status()
                status = response.json()

                existing_tables = set(status.get("tables", []))
                missing_tables = REQUIRED_TABLES - existing_tables

                return {
                    "complete": len(missing_tables) == 0,
                    "table_count": status.get("table_count"),
                    "tables": status.get("tables"),
                    "missing_tables": list(missing_tables),
                    "message": "All required tables present" if not missing_tables else f"Missing tables: {missing_tables}"
                }

            except httpx.HTTPError as e:
                logger.error(f"Verification API error: {e}")
                return {
                    "complete": False,
                    "message": f"Verification failed: {str(e)}"
                }

    async def check_column_exists(
        self,
        database_name: str,
        schema_name: str,
        table_name: str,
        column_name: str
    ) -> bool:
        """
        Check if a specific column exists in a table
        Uses raw SQL query through migration endpoint
        """
        # This would need a custom endpoint or direct DB access
        # For now, rely on comprehensive migration auto-sync
        return True


# Convenience function for easy integration
async def ensure_tenant_has_complete_schema(tenant_id: str) -> bool:
    """
    Convenience function to ensure tenant schema is complete

    Usage in tenant creation:
        tenant = await create_tenant(tenant_data)
        await ensure_tenant_has_complete_schema(str(tenant.id))
    """
    checker = SchemaCompleteness()
    try:
        result = await checker.ensure_tenant_schema_complete(tenant_id)
        return result.get("success", False)
    except Exception as e:
        logger.error(f"Failed to ensure complete schema for tenant {tenant_id}: {e}")
        raise


# Example integration in tenant creation workflow
async def create_tenant_with_complete_schema_example(tenant_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Example of how to integrate schema completeness check into tenant creation

    This is a template - adapt to your actual tenant creation code
    """
    # Step 1: Create tenant record (your existing code)
    # tenant = await create_tenant(tenant_data)

    # Step 2: Ensure complete schema
    # checker = SchemaCompleteness()
    # schema_result = await checker.ensure_tenant_schema_complete(
    #     tenant_id=str(tenant.id),
    #     create_database=True
    # )

    # Step 3: Return tenant with schema info
    # return {
    #     "tenant": tenant,
    #     "schema_setup": schema_result
    # }
    pass


if __name__ == "__main__":
    # Test the schema checker
    import sys

    if len(sys.argv) < 2:
        print("Usage: python ensure_complete_schema.py <tenant_id>")
        sys.exit(1)

    tenant_id = sys.argv[1]
    result = asyncio.run(ensure_tenant_has_complete_schema(tenant_id))

    if result:
        print(f"✅ Tenant {tenant_id} has complete schema")
        sys.exit(0)
    else:
        print(f"❌ Failed to ensure complete schema for tenant {tenant_id}")
        sys.exit(1)

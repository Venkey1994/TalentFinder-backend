#!/usr/bin/env python3
"""
Migration Script: Local Filesystem → MinIO S3 Storage
Migrates all resume files from local uploads directory to MinIO
Updates database records with new S3 paths
"""
import os
import sys
import logging
from pathlib import Path
from datetime import datetime
from uuid import UUID
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from minio import Minio
from minio.error import S3Error

# Add app to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.config import settings

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('migration_to_minio.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class MinIOMigration:
    """Handles migration of files from local filesystem to MinIO"""

    def __init__(
        self,
        minio_endpoint: str,
        minio_access_key: str,
        minio_secret_key: str,
        minio_bucket: str,
        minio_secure: bool = True,
        local_upload_dir: str = None,
        database_url: str = None,
        dry_run: bool = False,
    ):
        """Initialize migration"""
        self.dry_run = dry_run
        self.local_upload_dir = local_upload_dir or settings.UPLOAD_DIR
        self.bucket_name = minio_bucket

        # Initialize MinIO client
        self.minio_client = Minio(
            endpoint=minio_endpoint,
            access_key=minio_access_key,
            secret_key=minio_secret_key,
            secure=minio_secure,
        )

        # Initialize database connection
        if database_url is None:
            database_url = f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"

        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

        # Migration stats
        self.stats = {
            "total_files": 0,
            "uploaded_files": 0,
            "skipped_files": 0,
            "failed_files": 0,
            "updated_records": 0,
            "total_bytes": 0,
            "start_time": None,
            "end_time": None,
        }

    def ensure_bucket_exists(self):
        """Ensure MinIO bucket exists"""
        try:
            if not self.minio_client.bucket_exists(self.bucket_name):
                if self.dry_run:
                    logger.info(f"[DRY RUN] Would create bucket: {self.bucket_name}")
                else:
                    self.minio_client.make_bucket(self.bucket_name)
                    logger.info(f"✅ Created bucket: {self.bucket_name}")
            else:
                logger.info(f"✅ Bucket exists: {self.bucket_name}")
        except S3Error as e:
            logger.error(f"❌ Error ensuring bucket exists: {e}")
            raise

    def get_tenant_schemas(self, db: Session) -> list:
        """Get all tenant schemas/databases"""
        try:
            # Get all tenants from main database
            result = db.execute(text("""
                SELECT id, database_name, schema_name
                FROM tenants
                WHERE is_active = true
                ORDER BY created_at
            """))
            tenants = result.fetchall()
            logger.info(f"Found {len(tenants)} active tenants")
            return tenants
        except Exception as e:
            logger.error(f"❌ Error fetching tenants: {e}")
            return []

    def get_resumes_for_tenant(self, db: Session, tenant_id: str) -> list:
        """Get all resume records for a tenant"""
        try:
            result = db.execute(text("""
                SELECT id, file_path, file_name, file_size, tenant_id, uploaded_by, folder_id
                FROM resumes
                WHERE tenant_id = :tenant_id
                  AND is_active = true
                  AND file_path IS NOT NULL
                  AND file_path NOT LIKE 's3://%'
                ORDER BY created_at
            """), {"tenant_id": tenant_id})

            resumes = result.fetchall()
            return resumes
        except Exception as e:
            logger.error(f"❌ Error fetching resumes for tenant {tenant_id}: {e}")
            return []

    def upload_file_to_minio(self, local_path: str, object_name: str) -> Optional[str]:
        """Upload a file to MinIO"""
        try:
            if not os.path.exists(local_path):
                logger.warning(f"⚠️  File not found: {local_path}")
                return None

            # Read file
            with open(local_path, 'rb') as f:
                file_content = f.read()

            file_size = len(file_content)

            # Get content type from file extension
            import mimetypes
            content_type, _ = mimetypes.guess_type(local_path)
            if not content_type:
                content_type = "application/octet-stream"

            if self.dry_run:
                logger.info(f"[DRY RUN] Would upload: {local_path} → s3://{self.bucket_name}/{object_name}")
                s3_path = f"s3://{self.bucket_name}/{object_name}"
            else:
                # Upload to MinIO
                import io
                self.minio_client.put_object(
                    bucket_name=self.bucket_name,
                    object_name=object_name,
                    data=io.BytesIO(file_content),
                    length=file_size,
                    content_type=content_type,
                )

                s3_path = f"s3://{self.bucket_name}/{object_name}"
                logger.info(f"✅ Uploaded: {local_path} → {s3_path} ({file_size} bytes)")

            self.stats["total_bytes"] += file_size
            return s3_path

        except S3Error as e:
            logger.error(f"❌ MinIO upload error for {local_path}: {e}")
            return None
        except Exception as e:
            logger.error(f"❌ Upload error for {local_path}: {e}")
            return None

    def update_resume_record(self, db: Session, resume_id: str, s3_path: str) -> bool:
        """Update resume record with new S3 path"""
        try:
            if self.dry_run:
                logger.info(f"[DRY RUN] Would update resume {resume_id} with path: {s3_path}")
                return True

            db.execute(
                text("""
                    UPDATE resumes
                    SET file_path = :s3_path,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :resume_id
                """),
                {"resume_id": resume_id, "s3_path": s3_path}
            )
            db.commit()
            logger.info(f"✅ Updated resume {resume_id} with S3 path")
            return True

        except Exception as e:
            logger.error(f"❌ Database update error for resume {resume_id}: {e}")
            db.rollback()
            return False

    def migrate_tenant(self, tenant_id: str, database_name: str, schema_name: Optional[str] = None):
        """Migrate all files for a single tenant"""
        logger.info(f"\n{'='*80}")
        logger.info(f"📦 Migrating Tenant: {tenant_id}")
        logger.info(f"   Database: {database_name}, Schema: {schema_name or 'public'}")
        logger.info(f"{'='*80}")

        # Create database connection for this tenant
        tenant_db_url = f"postgresql+psycopg2://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"
        tenant_engine = create_engine(tenant_db_url, pool_pre_ping=True)
        TenantSession = sessionmaker(autocommit=False, autoflush=False, bind=tenant_engine)

        db = TenantSession()

        try:
            # Set search path if schema is specified
            if schema_name:
                db.execute(text(f'SET search_path TO "{schema_name}", public'))
                db.commit()

            # Get all resumes for this tenant
            resumes = self.get_resumes_for_tenant(db, tenant_id)

            if not resumes:
                logger.info(f"   No resumes to migrate for tenant {tenant_id}")
                return

            logger.info(f"   Found {len(resumes)} resumes to migrate")

            tenant_uploaded = 0
            tenant_failed = 0
            tenant_skipped = 0

            for resume in resumes:
                resume_id = resume[0]
                local_path = resume[1]
                file_name = resume[2]

                self.stats["total_files"] += 1

                # Skip if already S3 path
                if local_path and local_path.startswith("s3://"):
                    logger.info(f"   ⏭️  Already S3: {file_name}")
                    self.stats["skipped_files"] += 1
                    tenant_skipped += 1
                    continue

                # Construct MinIO object name: {tenant_id}/{filename}
                # Extract just the filename from the full path
                if local_path:
                    filename_only = os.path.basename(local_path)
                else:
                    filename_only = file_name

                object_name = f"{tenant_id}/{filename_only}"

                # Check if file already exists in MinIO
                try:
                    if not self.dry_run:
                        self.minio_client.stat_object(self.bucket_name, object_name)
                        logger.info(f"   ⏭️  Already in MinIO: {object_name}")
                        # Update database record even if file exists
                        s3_path = f"s3://{self.bucket_name}/{object_name}"
                        if self.update_resume_record(db, resume_id, s3_path):
                            self.stats["updated_records"] += 1
                        self.stats["skipped_files"] += 1
                        tenant_skipped += 1
                        continue
                except S3Error as e:
                    if e.code != "NoSuchKey":
                        logger.error(f"   ❌ Error checking MinIO: {e}")

                # Upload file to MinIO
                if local_path and os.path.exists(local_path):
                    s3_path = self.upload_file_to_minio(local_path, object_name)

                    if s3_path:
                        # Update database record
                        if self.update_resume_record(db, resume_id, s3_path):
                            self.stats["uploaded_files"] += 1
                            self.stats["updated_records"] += 1
                            tenant_uploaded += 1
                        else:
                            self.stats["failed_files"] += 1
                            tenant_failed += 1
                    else:
                        self.stats["failed_files"] += 1
                        tenant_failed += 1
                else:
                    logger.warning(f"   ⚠️  File not found: {local_path}")
                    self.stats["failed_files"] += 1
                    tenant_failed += 1

            logger.info(f"\n   Tenant Summary:")
            logger.info(f"   ✅ Uploaded: {tenant_uploaded}")
            logger.info(f"   ⏭️  Skipped: {tenant_skipped}")
            logger.info(f"   ❌ Failed: {tenant_failed}")

        except Exception as e:
            logger.error(f"❌ Error migrating tenant {tenant_id}: {e}")
            import traceback
            traceback.print_exc()

        finally:
            db.close()

    def run_migration(self):
        """Run the full migration process"""
        self.stats["start_time"] = datetime.now()

        logger.info(f"\n{'='*80}")
        logger.info(f"🚀 Starting MinIO Migration")
        logger.info(f"{'='*80}")
        logger.info(f"MinIO Endpoint: {self.minio_client._endpoint_url}")
        logger.info(f"Bucket: {self.bucket_name}")
        logger.info(f"Local Upload Dir: {self.local_upload_dir}")
        logger.info(f"Dry Run: {self.dry_run}")
        logger.info(f"{'='*80}\n")

        try:
            # Ensure bucket exists
            self.ensure_bucket_exists()

            # Get all tenants
            main_db = self.SessionLocal()
            tenants = self.get_tenant_schemas(main_db)
            main_db.close()

            if not tenants:
                logger.error("❌ No active tenants found!")
                return

            # Migrate each tenant
            for idx, tenant in enumerate(tenants, 1):
                tenant_id = str(tenant[0])
                database_name = tenant[1]
                schema_name = tenant[2]

                logger.info(f"\n[{idx}/{len(tenants)}] Migrating tenant: {tenant_id}")

                self.migrate_tenant(tenant_id, database_name, schema_name)

            # Print final summary
            self.stats["end_time"] = datetime.now()
            duration = self.stats["end_time"] - self.stats["start_time"]

            logger.info(f"\n{'='*80}")
            logger.info(f"✅ Migration Complete!")
            logger.info(f"{'='*80}")
            logger.info(f"Total Files Processed: {self.stats['total_files']}")
            logger.info(f"✅ Successfully Uploaded: {self.stats['uploaded_files']}")
            logger.info(f"⏭️  Skipped (already migrated): {self.stats['skipped_files']}")
            logger.info(f"❌ Failed: {self.stats['failed_files']}")
            logger.info(f"📝 Database Records Updated: {self.stats['updated_records']}")
            logger.info(f"💾 Total Data Migrated: {self.stats['total_bytes'] / (1024*1024):.2f} MB")
            logger.info(f"⏱️  Duration: {duration}")
            logger.info(f"{'='*80}\n")

        except Exception as e:
            logger.error(f"❌ Migration failed: {e}")
            import traceback
            traceback.print_exc()
            raise


def main():
    """Main entry point"""
    import argparse

    parser = argparse.ArgumentParser(description="Migrate resume files from local filesystem to MinIO")
    parser.add_argument(
        "--endpoint",
        default="minio1.mo.vc",
        help="MinIO endpoint (default: minio1.mo.vc)"
    )
    parser.add_argument(
        "--access-key",
        default="systemadmin@xmedia.in",
        help="MinIO access key"
    )
    parser.add_argument(
        "--secret-key",
        default="minio@123",
        help="MinIO secret key"
    )
    parser.add_argument(
        "--bucket",
        default="talentflow-resumes",
        help="MinIO bucket name (default: talentflow-resumes)"
    )
    parser.add_argument(
        "--no-secure",
        action="store_true",
        help="Disable HTTPS (use HTTP)"
    )
    parser.add_argument(
        "--upload-dir",
        help="Local upload directory (default: from settings)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run in dry-run mode (no actual uploads or DB changes)"
    )

    args = parser.parse_args()

    # Confirm before running
    if not args.dry_run:
        print("\n⚠️  WARNING: This will migrate all resume files to MinIO and update database records.")
        print("⚠️  Make sure you have backed up your database and files!")
        confirm = input("\nProceed with migration? (yes/no): ")
        if confirm.lower() != "yes":
            print("❌ Migration cancelled.")
            return

    # Run migration
    migration = MinIOMigration(
        minio_endpoint=args.endpoint,
        minio_access_key=args.access_key,
        minio_secret_key=args.secret_key,
        minio_bucket=args.bucket,
        minio_secure=not args.no_secure,
        local_upload_dir=args.upload_dir,
        dry_run=args.dry_run,
    )

    migration.run_migration()


if __name__ == "__main__":
    main()

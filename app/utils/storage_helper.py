"""
Storage Helper - Unified interface for local filesystem and MinIO S3 storage
Automatically uses MinIO if USE_MINIO=true in config, otherwise uses local filesystem
"""
import os
import io
from uuid import uuid4
from typing import Optional, BinaryIO
from pathlib import Path

from app.config import settings


class StorageHelper:
    """Unified storage interface supporting both local filesystem and MinIO"""

    def __init__(self):
        """Initialize storage helper"""
        self.use_minio = settings.USE_MINIO
        self.minio_service = None

        if self.use_minio:
            from app.services.minio_service import get_minio_service
            self.minio_service = get_minio_service()
            print(f"[STORAGE] Using MinIO: {settings.MINIO_ENDPOINT}/{settings.MINIO_BUCKET}")
        else:
            print(f"[STORAGE] Using local filesystem: {settings.UPLOAD_DIR}")

    @staticmethod
    def _make_tenant_folder(tenant_id: str, tenant_name: str = None) -> str:
        """Build folder name: '{tenant_id}_{slug}' if name given, else just '{tenant_id}'"""
        if not tenant_name:
            return tenant_id
        import re
        slug = re.sub(r'[^a-zA-Z0-9]+', '_', tenant_name).strip('_')[:40]
        return f"{tenant_id}_{slug}" if slug else tenant_id

    def save_file(
        self,
        file_content: bytes,
        tenant_id: str,
        file_name: str,
        content_type: str = "application/octet-stream",
        tenant_name: str = None,
    ) -> str:
        """
        Save a file to storage (MinIO or local filesystem)

        Args:
            file_content: File content as bytes
            tenant_id: Tenant UUID
            file_name: Original file name
            content_type: MIME type

        Returns:
            Storage path (S3 URL or local file path)
        """
        # Generate unique filename keeping original name readable
        import re
        short_id = str(uuid4())[:8]
        safe_name = re.sub(r'[^\w\-.]', '_', file_name)[:80].strip('_')
        unique_name = f"{short_id}_{safe_name}"

        if self.use_minio:
            # Upload to MinIO
            folder = self._make_tenant_folder(tenant_id, tenant_name)
            object_name = f"{folder}/{unique_name}"
            s3_path = self.minio_service.upload_file(
                file_content=file_content,
                object_name=object_name,
                content_type=content_type,
                metadata={
                    "original_filename": file_name,
                    "tenant_id": tenant_id,
                }
            )
            return s3_path

        else:
            # Save to local filesystem
            upload_dir = os.path.join(settings.UPLOAD_DIR, tenant_id)
            os.makedirs(upload_dir, exist_ok=True)

            file_path = os.path.join(upload_dir, unique_name)

            # Synchronous write with fsync for data integrity
            with open(file_path, "wb") as f:
                f.write(file_content)
                f.flush()
                os.fsync(f.fileno())

            print(f"[STORAGE-LOCAL] Saved: {file_path} ({len(file_content)} bytes)")
            return file_path

    def read_file(self, file_path: str) -> bytes:
        """
        Read a file from storage

        Args:
            file_path: Storage path (S3 URL or local file path)

        Returns:
            File content as bytes
        """
        if file_path.startswith("s3://"):
            # Download from MinIO
            if not self.minio_service:
                from app.services.minio_service import get_minio_service
                self.minio_service = get_minio_service()

            try:
                return self.minio_service.download_from_s3_path(file_path)
            except Exception as e:
                # Translate NoSuchKey into FileNotFoundError so callers can return 404
                if hasattr(e, 'code') and e.code == 'NoSuchKey':
                    raise FileNotFoundError(f"File not found in storage: {file_path}") from e
                raise

        else:
            # Read from local filesystem
            with open(file_path, 'rb') as f:
                return f.read()

    def delete_file(self, file_path: str) -> bool:
        """
        Delete a file from storage

        Args:
            file_path: Storage path (S3 URL or local file path)

        Returns:
            True if successful
        """
        if file_path.startswith("s3://"):
            # Delete from MinIO
            if not self.minio_service:
                from app.services.minio_service import get_minio_service
                self.minio_service = get_minio_service()

            bucket_name, object_name = self.minio_service.parse_s3_path(file_path)
            return self.minio_service.delete_file(object_name)

        else:
            # Delete from local filesystem
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                    print(f"[STORAGE-LOCAL] Deleted: {file_path}")
                    return True
                return False
            except Exception as e:
                print(f"[STORAGE-LOCAL] Delete error: {e}")
                return False

    def file_exists(self, file_path: str) -> bool:
        """
        Check if file exists in storage

        Args:
            file_path: Storage path (S3 URL or local file path)

        Returns:
            True if exists
        """
        if file_path.startswith("s3://"):
            # Check MinIO
            if not self.minio_service:
                from app.services.minio_service import get_minio_service
                self.minio_service = get_minio_service()

            bucket_name, object_name = self.minio_service.parse_s3_path(file_path)
            return self.minio_service.file_exists(object_name)

        else:
            # Check local filesystem
            return os.path.exists(file_path)

    def get_file_url(self, file_path: str, expires_hours: int = 1) -> str:
        """
        Get a URL for accessing the file

        Args:
            file_path: Storage path (S3 URL or local file path)
            expires_hours: URL expiration time in hours (for presigned URLs)

        Returns:
            URL string
        """
        if file_path.startswith("s3://"):
            # Generate presigned URL for MinIO
            if not self.minio_service:
                from app.services.minio_service import get_minio_service
                self.minio_service = get_minio_service()

            from datetime import timedelta
            bucket_name, object_name = self.minio_service.parse_s3_path(file_path)
            return self.minio_service.get_presigned_url(
                object_name,
                expires=timedelta(hours=expires_hours)
            )

        else:
            # For local filesystem, return the file path
            # (Note: In production, you'd serve this via a secure endpoint)
            return file_path

    def get_storage_stats(self, tenant_id: Optional[str] = None) -> dict:
        """
        Get storage statistics

        Args:
            tenant_id: Optional tenant ID to filter by

        Returns:
            Dict with storage stats
        """
        if self.use_minio and self.minio_service:
            return self.minio_service.get_storage_stats(tenant_id)

        else:
            # Calculate local filesystem stats
            if tenant_id:
                tenant_dir = os.path.join(settings.UPLOAD_DIR, tenant_id)
            else:
                tenant_dir = settings.UPLOAD_DIR

            total_size = 0
            file_count = 0

            if os.path.exists(tenant_dir):
                for root, dirs, files in os.walk(tenant_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        if os.path.isfile(file_path):
                            total_size += os.path.getsize(file_path)
                            file_count += 1

            return {
                "tenant_id": tenant_id,
                "file_count": file_count,
                "total_size_bytes": total_size,
                "total_size_mb": round(total_size / (1024 * 1024), 2),
                "total_size_gb": round(total_size / (1024 * 1024 * 1024), 2),
            }


# Global instance
_storage_helper = None


def get_storage_helper() -> StorageHelper:
    """Get or create storage helper singleton"""
    global _storage_helper
    if _storage_helper is None:
        _storage_helper = StorageHelper()
    return _storage_helper

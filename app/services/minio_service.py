"""
MinIO Service for S3-Compatible Object Storage
Handles file upload, download, and management in MinIO
"""
import io
import logging
from typing import Optional, BinaryIO
from datetime import timedelta
from minio import Minio
from minio.error import S3Error

from app.config import settings

logger = logging.getLogger(__name__)


class MinIOService:
    """Service for interacting with MinIO object storage"""

    def __init__(self):
        """Initialize MinIO client"""
        self.client = Minio(
            endpoint=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
        )
        self.bucket_name = settings.MINIO_BUCKET
        self._ensure_bucket_exists()

    def _ensure_bucket_exists(self):
        """Ensure the bucket exists, create if not"""
        try:
            if not self.client.bucket_exists(self.bucket_name):
                self.client.make_bucket(self.bucket_name)
                logger.info(f"[MINIO] Created bucket: {self.bucket_name}")

                # Set bucket policy for public read (optional - adjust as needed)
                # For private buckets, remove this section
                policy = {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"AWS": "*"},
                            "Action": ["s3:GetObject"],
                            "Resource": [f"arn:aws:s3:::{self.bucket_name}/*"]
                        }
                    ]
                }
                import json
                self.client.set_bucket_policy(self.bucket_name, json.dumps(policy))
            else:
                logger.info(f"[MINIO] Bucket exists: {self.bucket_name}")
        except S3Error as e:
            logger.error(f"[MINIO] Error ensuring bucket exists: {e}")
            raise

    def upload_file(
        self,
        file_content: bytes,
        object_name: str,
        content_type: str = "application/octet-stream",
        metadata: Optional[dict] = None,
    ) -> str:
        """
        Upload a file to MinIO

        Args:
            file_content: File content as bytes
            object_name: Object name (path) in bucket (e.g., "tenant_id/uuid.pdf")
            content_type: MIME type of the file
            metadata: Optional metadata dictionary

        Returns:
            S3 URL path: s3://bucket/object_name
        """
        try:
            self.client.put_object(
                bucket_name=self.bucket_name,
                object_name=object_name,
                data=io.BytesIO(file_content),
                length=len(file_content),
                content_type=content_type,
                metadata=metadata or {},
            )

            s3_path = f"s3://{self.bucket_name}/{object_name}"
            logger.info(f"[MINIO] Uploaded: {s3_path} ({len(file_content)} bytes)")
            return s3_path

        except S3Error as e:
            logger.error(f"[MINIO] Upload error: {e}")
            raise

    def upload_file_stream(
        self,
        file_stream: BinaryIO,
        object_name: str,
        file_size: int,
        content_type: str = "application/octet-stream",
        metadata: Optional[dict] = None,
    ) -> str:
        """
        Upload a file stream to MinIO (for large files)

        Args:
            file_stream: File stream object
            object_name: Object name (path) in bucket
            file_size: Size of the file in bytes
            content_type: MIME type of the file
            metadata: Optional metadata dictionary

        Returns:
            S3 URL path: s3://bucket/object_name
        """
        try:
            self.client.put_object(
                bucket_name=self.bucket_name,
                object_name=object_name,
                data=file_stream,
                length=file_size,
                content_type=content_type,
                metadata=metadata or {},
            )

            s3_path = f"s3://{self.bucket_name}/{object_name}"
            logger.info(f"[MINIO] Uploaded stream: {s3_path} ({file_size} bytes)")
            return s3_path

        except S3Error as e:
            logger.error(f"[MINIO] Stream upload error: {e}")
            raise

    def download_file(self, object_name: str) -> bytes:
        """
        Download a file from MinIO

        Args:
            object_name: Object name (path) in bucket

        Returns:
            File content as bytes
        """
        try:
            response = self.client.get_object(self.bucket_name, object_name)
            file_content = response.read()
            response.close()
            response.release_conn()

            logger.info(f"[MINIO] Downloaded: {object_name} ({len(file_content)} bytes)")
            return file_content

        except S3Error as e:
            logger.error(f"[MINIO] Download error for {object_name}: {e}")
            raise

    def get_file_stream(self, object_name: str):
        """
        Get a file stream from MinIO (for large files)

        Args:
            object_name: Object name (path) in bucket

        Returns:
            File stream object
        """
        try:
            response = self.client.get_object(self.bucket_name, object_name)
            logger.info(f"[MINIO] Opened stream: {object_name}")
            return response

        except S3Error as e:
            logger.error(f"[MINIO] Stream error for {object_name}: {e}")
            raise

    def delete_file(self, object_name: str) -> bool:
        """
        Delete a file from MinIO

        Args:
            object_name: Object name (path) in bucket

        Returns:
            True if successful, False otherwise
        """
        try:
            self.client.remove_object(self.bucket_name, object_name)
            logger.info(f"[MINIO] Deleted: {object_name}")
            return True

        except S3Error as e:
            logger.error(f"[MINIO] Delete error for {object_name}: {e}")
            return False

    def delete_files(self, object_names: list) -> dict:
        """
        Delete multiple files from MinIO

        Args:
            object_names: List of object names to delete

        Returns:
            Dict with success/failure counts
        """
        from minio.deleteobjects import DeleteObject

        try:
            delete_objects = [DeleteObject(name) for name in object_names]
            errors = list(self.client.remove_objects(self.bucket_name, delete_objects))

            success_count = len(object_names) - len(errors)
            logger.info(f"[MINIO] Bulk delete: {success_count} succeeded, {len(errors)} failed")

            return {
                "success_count": success_count,
                "error_count": len(errors),
                "errors": [str(e) for e in errors],
            }

        except S3Error as e:
            logger.error(f"[MINIO] Bulk delete error: {e}")
            raise

    def file_exists(self, object_name: str) -> bool:
        """
        Check if a file exists in MinIO

        Args:
            object_name: Object name (path) in bucket

        Returns:
            True if exists, False otherwise
        """
        try:
            self.client.stat_object(self.bucket_name, object_name)
            return True
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            logger.error(f"[MINIO] Error checking existence of {object_name}: {e}")
            raise

    def get_file_info(self, object_name: str) -> dict:
        """
        Get file metadata from MinIO

        Args:
            object_name: Object name (path) in bucket

        Returns:
            Dict with file metadata
        """
        try:
            stat = self.client.stat_object(self.bucket_name, object_name)
            return {
                "size": stat.size,
                "etag": stat.etag,
                "content_type": stat.content_type,
                "last_modified": stat.last_modified,
                "metadata": stat.metadata,
            }

        except S3Error as e:
            logger.error(f"[MINIO] Stat error for {object_name}: {e}")
            raise

    def get_presigned_url(
        self, object_name: str, expires: timedelta = timedelta(hours=1)
    ) -> str:
        """
        Generate a presigned URL for temporary access to a file

        Args:
            object_name: Object name (path) in bucket
            expires: URL expiration time (default: 1 hour)

        Returns:
            Presigned URL string
        """
        try:
            url = self.client.presigned_get_object(
                bucket_name=self.bucket_name,
                object_name=object_name,
                expires=expires,
            )
            logger.info(f"[MINIO] Generated presigned URL for: {object_name}")
            return url

        except S3Error as e:
            logger.error(f"[MINIO] Presigned URL error for {object_name}: {e}")
            raise

    def list_files(self, prefix: str = "", recursive: bool = True) -> list:
        """
        List files in MinIO bucket

        Args:
            prefix: Prefix to filter objects (e.g., "tenant_id/")
            recursive: Whether to list recursively

        Returns:
            List of object names
        """
        try:
            objects = self.client.list_objects(
                bucket_name=self.bucket_name,
                prefix=prefix,
                recursive=recursive,
            )

            object_names = [obj.object_name for obj in objects]
            logger.info(f"[MINIO] Listed {len(object_names)} objects with prefix: {prefix}")
            return object_names

        except S3Error as e:
            logger.error(f"[MINIO] List error with prefix {prefix}: {e}")
            raise

    def copy_file(self, source_object: str, dest_object: str) -> str:
        """
        Copy a file within MinIO

        Args:
            source_object: Source object name
            dest_object: Destination object name

        Returns:
            S3 URL of destination
        """
        try:
            from minio.commonconfig import CopySource

            self.client.copy_object(
                bucket_name=self.bucket_name,
                object_name=dest_object,
                source=CopySource(self.bucket_name, source_object),
            )

            dest_path = f"s3://{self.bucket_name}/{dest_object}"
            logger.info(f"[MINIO] Copied {source_object} to {dest_object}")
            return dest_path

        except S3Error as e:
            logger.error(f"[MINIO] Copy error: {e}")
            raise

    @staticmethod
    def parse_s3_path(s3_path: str) -> tuple:
        """
        Parse S3 path into bucket and object name

        Args:
            s3_path: S3 path (e.g., "s3://bucket/path/to/file.pdf")

        Returns:
            Tuple of (bucket_name, object_name)
        """
        if not s3_path.startswith("s3://"):
            raise ValueError(f"Invalid S3 path: {s3_path}")

        # Remove s3:// prefix
        path = s3_path[5:]
        parts = path.split("/", 1)

        if len(parts) != 2:
            raise ValueError(f"Invalid S3 path format: {s3_path}")

        bucket_name, object_name = parts
        return bucket_name, object_name

    def download_from_s3_path(self, s3_path: str) -> bytes:
        """
        Download file using full S3 path

        Args:
            s3_path: Full S3 path (e.g., "s3://bucket/path/to/file.pdf")

        Returns:
            File content as bytes
        """
        bucket_name, object_name = self.parse_s3_path(s3_path)

        if bucket_name != self.bucket_name:
            raise ValueError(f"Bucket mismatch: expected {self.bucket_name}, got {bucket_name}")

        return self.download_file(object_name)

    def get_storage_stats(self, tenant_id: Optional[str] = None) -> dict:
        """
        Get storage statistics for a tenant or entire bucket

        Args:
            tenant_id: Optional tenant ID to filter by

        Returns:
            Dict with storage statistics
        """
        prefix = f"{tenant_id}/" if tenant_id else ""

        try:
            objects = self.client.list_objects(
                bucket_name=self.bucket_name,
                prefix=prefix,
                recursive=True,
            )

            total_size = 0
            file_count = 0

            for obj in objects:
                total_size += obj.size
                file_count += 1

            stats = {
                "tenant_id": tenant_id,
                "file_count": file_count,
                "total_size_bytes": total_size,
                "total_size_mb": round(total_size / (1024 * 1024), 2),
                "total_size_gb": round(total_size / (1024 * 1024 * 1024), 2),
            }

            logger.info(f"[MINIO] Storage stats for {tenant_id or 'all'}: {stats}")
            return stats

        except S3Error as e:
            logger.error(f"[MINIO] Stats error: {e}")
            raise


# Global instance
_minio_service = None


def get_minio_service() -> MinIOService:
    """Get or create MinIO service singleton"""
    global _minio_service
    if _minio_service is None:
        _minio_service = MinIOService()
    return _minio_service

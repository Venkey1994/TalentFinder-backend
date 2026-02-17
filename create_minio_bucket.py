#!/usr/bin/env python3
"""
Create TalentFlow Resumes Bucket in MinIO
Simple script to create the bucket before enabling MinIO
"""
from minio import Minio
from minio.error import S3Error

# MinIO configuration (same as location--kani.a)
MINIO_ENDPOINT = "143.1.1.104:9198"
MINIO_ACCESS_KEY = "systemadmin@xmedia.in"
MINIO_SECRET_KEY = "minio@123"
MINIO_BUCKET = "talentflow-resumes"
MINIO_SECURE = False

def create_bucket():
    """Create MinIO bucket if it doesn't exist"""
    try:
        # Initialize MinIO client
        print(f"🔗 Connecting to MinIO: {MINIO_ENDPOINT}")
        client = Minio(
            endpoint=MINIO_ENDPOINT,
            access_key=MINIO_ACCESS_KEY,
            secret_key=MINIO_SECRET_KEY,
            secure=MINIO_SECURE
        )

        # Check if bucket exists
        if client.bucket_exists(MINIO_BUCKET):
            print(f"✅ Bucket '{MINIO_BUCKET}' already exists")
        else:
            # Create bucket
            client.make_bucket(MINIO_BUCKET)
            print(f"✅ Bucket '{MINIO_BUCKET}' created successfully!")

        # List all buckets to verify
        print("\n📦 Available buckets:")
        buckets = client.list_buckets()
        for bucket in buckets:
            marker = "✓" if bucket.name == MINIO_BUCKET else " "
            print(f"  [{marker}] {bucket.name}")

        return True

    except S3Error as e:
        print(f"❌ Error: {e}")
        return False
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        return False


if __name__ == "__main__":
    print("=" * 60)
    print("TalentFlow MinIO Bucket Setup")
    print("=" * 60)
    print()

    success = create_bucket()

    print()
    if success:
        print("✅ Setup complete! You can now enable MinIO in .env:")
        print("   USE_MINIO=true")
    else:
        print("❌ Setup failed. Please check your MinIO credentials.")
    print("=" * 60)

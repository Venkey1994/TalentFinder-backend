#!/bin/bash

# TalentFlow Storage Switcher
# Quick script to switch between local filesystem and MinIO storage

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$SCRIPT_DIR/.env"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo ""
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}   TalentFlow Storage Switcher${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# Check if .env exists
if [ ! -f "$ENV_FILE" ]; then
    echo -e "${RED}❌ Error: .env file not found at $ENV_FILE${NC}"
    exit 1
fi

# Read current storage mode
CURRENT_MODE=$(grep "^USE_MINIO=" "$ENV_FILE" | cut -d'=' -f2)

echo -e "Current Storage Mode: ${YELLOW}$([ "$CURRENT_MODE" = "true" ] && echo "MinIO" || echo "Local Filesystem")${NC}"
echo ""
echo "Select storage mode:"
echo "  1) Local Filesystem (files stored in uploads/ directory)"
echo "  2) MinIO S3 (files stored in MinIO cloud storage)"
echo "  3) Cancel"
echo ""
read -p "Enter choice [1-3]: " choice

case $choice in
    1)
        NEW_MODE="false"
        MODE_NAME="Local Filesystem"
        ;;
    2)
        NEW_MODE="true"
        MODE_NAME="MinIO S3"
        ;;
    3)
        echo "Cancelled."
        exit 0
        ;;
    *)
        echo -e "${RED}Invalid choice. Exiting.${NC}"
        exit 1
        ;;
esac

# Check if already in selected mode
if [ "$CURRENT_MODE" = "$NEW_MODE" ]; then
    echo -e "${YELLOW}⚠️  Already using $MODE_NAME. No changes needed.${NC}"
    exit 0
fi

# Confirm switch
echo ""
echo -e "${YELLOW}⚠️  WARNING: This will switch storage mode to: $MODE_NAME${NC}"
echo ""

if [ "$NEW_MODE" = "true" ]; then
    echo "Before switching to MinIO:"
    echo "  1. Make sure MinIO credentials are configured in .env"
    echo "  2. Run migration: python3 migrate_to_minio.py"
    echo "  3. Verify files are accessible in MinIO"
    echo ""
fi

read -p "Continue? (yes/no): " confirm

if [ "$confirm" != "yes" ]; then
    echo "Cancelled."
    exit 0
fi

# Update .env file
echo ""
echo -e "${BLUE}Updating configuration...${NC}"
sed -i "s/^USE_MINIO=.*/USE_MINIO=$NEW_MODE/" "$ENV_FILE"

echo -e "${GREEN}✅ Configuration updated!${NC}"
echo ""

# Ask to restart services
read -p "Restart backend and Celery services now? (yes/no): " restart

if [ "$restart" = "yes" ]; then
    echo ""
    echo -e "${BLUE}Restarting services...${NC}"

    # Kill uvicorn
    echo "Stopping backend..."
    pkill -f uvicorn || true
    sleep 2

    # Start backend
    echo "Starting backend..."
    cd "$SCRIPT_DIR"
    nohup uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > backend.log 2>&1 &
    sleep 2

    # Restart Celery
    echo "Restarting Celery workers..."
    if [ -f "$SCRIPT_DIR/restart_celery_workers.sh" ]; then
        bash "$SCRIPT_DIR/restart_celery_workers.sh"
    else
        echo -e "${YELLOW}⚠️  restart_celery_workers.sh not found. Please restart Celery manually.${NC}"
    fi

    echo ""
    echo -e "${GREEN}✅ Services restarted!${NC}"
else
    echo ""
    echo -e "${YELLOW}⚠️  Please restart services manually:${NC}"
    echo "  pkill -f uvicorn"
    echo "  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &"
    echo "  ./restart_celery_workers.sh"
fi

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}   Storage mode switched to: $MODE_NAME${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""

# Show verification command
if [ "$NEW_MODE" = "true" ]; then
    echo "Verify MinIO connectivity:"
    echo "  python3 << 'EOF'"
    echo "  from app.services.minio_service import get_minio_service"
    echo "  minio = get_minio_service()"
    echo "  stats = minio.get_storage_stats()"
    echo "  print(f\"Files: {stats['file_count']}, Storage: {stats['total_size_gb']} GB\")"
    echo "  EOF"
else
    echo "Local storage directory:"
    echo "  ls -lh $SCRIPT_DIR/uploads/"
fi

echo ""

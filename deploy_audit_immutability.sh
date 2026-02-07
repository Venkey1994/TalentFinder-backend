#!/bin/bash

###############################################################################
# Deploy Immutable Audit Record Enforcement
#
# This script:
# 1. Applies SQL migrations to add database triggers
# 2. Runs Alembic migration
# 3. Restarts the backend
# 4. Runs verification tests
###############################################################################

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
POSTGRES_USER="${POSTGRES_USER:-postgres}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-postgres}"
POSTGRES_HOST="${POSTGRES_HOST:-localhost}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
SHARED_DB="${SHARED_DB:-talentflow_shared}"
LANDLORD_DB="${LANDLORD_DB:-talentflow_landlord}"

# Print colored message
print_message() {
    local color=$1
    local message=$2
    echo -e "${color}${message}${NC}"
}

print_header() {
    echo ""
    echo "================================================================================"
    print_message "$BLUE" "$1"
    echo "================================================================================"
    echo ""
}

# Check prerequisites
check_prerequisites() {
    print_header "Checking Prerequisites"

    # Check if PostgreSQL is accessible
    if ! PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d postgres -c "SELECT 1" > /dev/null 2>&1; then
        print_message "$RED" "❌ Cannot connect to PostgreSQL. Check credentials and connection."
        exit 1
    fi
    print_message "$GREEN" "✅ PostgreSQL connection verified"

    # Check if databases exist
    if ! PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -lqt | cut -d \| -f 1 | grep -qw $SHARED_DB; then
        print_message "$RED" "❌ Database $SHARED_DB does not exist"
        exit 1
    fi
    print_message "$GREEN" "✅ Database $SHARED_DB found"

    if ! PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -lqt | cut -d \| -f 1 | grep -qw $LANDLORD_DB; then
        print_message "$RED" "❌ Database $LANDLORD_DB does not exist"
        exit 1
    fi
    print_message "$GREEN" "✅ Database $LANDLORD_DB found"

    # Check if base immutability functions exist
    if ! PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $SHARED_DB -c "\df log_and_prevent_audit_modification" | grep -q "log_and_prevent_audit_modification"; then
        print_message "$YELLOW" "⚠️  Base immutability function not found. Will apply base migration first."
        BASE_MIGRATION_NEEDED=1
    else
        print_message "$GREEN" "✅ Base immutability functions exist"
        BASE_MIGRATION_NEEDED=0
    fi
}

# Apply base immutability migration if needed
apply_base_migration() {
    if [ "$BASE_MIGRATION_NEEDED" -eq 1 ]; then
        print_header "Applying Base Immutability Migration"

        print_message "$BLUE" "Applying to $SHARED_DB..."
        if [ -f "migrations/enforce_audit_immutability.sql" ]; then
            PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $SHARED_DB -f migrations/enforce_audit_immutability.sql
            print_message "$GREEN" "✅ Base migration applied to $SHARED_DB"
        else
            print_message "$RED" "❌ Base migration file not found: migrations/enforce_audit_immutability.sql"
            exit 1
        fi

        print_message "$BLUE" "Applying to $LANDLORD_DB..."
        if [ -f "migrations/enforce_audit_immutability_landlord.sql" ]; then
            PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $LANDLORD_DB -f migrations/enforce_audit_immutability_landlord.sql
            print_message "$GREEN" "✅ Base migration applied to $LANDLORD_DB"
        else
            print_message "$RED" "❌ Base migration file not found: migrations/enforce_audit_immutability_landlord.sql"
            exit 1
        fi
    else
        print_message "$GREEN" "✅ Base migration already applied, skipping"
    fi
}

# Apply core audit immutability triggers
apply_core_triggers() {
    print_header "Applying Core Audit Immutability Triggers"

    print_message "$BLUE" "Applying to $SHARED_DB..."
    if [ -f "migrations/add_core_audit_immutability.sql" ]; then
        PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $SHARED_DB -f migrations/add_core_audit_immutability.sql
        print_message "$GREEN" "✅ Core triggers applied to $SHARED_DB"
    else
        print_message "$RED" "❌ Migration file not found: migrations/add_core_audit_immutability.sql"
        exit 1
    fi

    print_message "$BLUE" "Applying to $LANDLORD_DB..."
    PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $LANDLORD_DB -f migrations/add_core_audit_immutability.sql
    print_message "$GREEN" "✅ Core triggers applied to $LANDLORD_DB"
}

# Verify triggers are installed
verify_triggers() {
    print_header "Verifying Trigger Installation"

    local expected_triggers=(
        "audit_logs:prevent_audit_log_modification"
        "unit_consumption_logs:prevent_unit_consumption_modification"
        "unit_adjustment_logs:prevent_unit_adjustment_modification"
    )

    local all_verified=1

    for trigger_spec in "${expected_triggers[@]}"; do
        IFS=':' read -r table trigger <<< "$trigger_spec"

        if PGPASSWORD=$POSTGRES_PASSWORD psql -h $POSTGRES_HOST -p $POSTGRES_PORT -U $POSTGRES_USER -d $SHARED_DB -c "\
            SELECT 1 FROM information_schema.triggers \
            WHERE event_object_table = '$table' \
            AND trigger_name = '$trigger'" | grep -q "(1 row)"; then
            print_message "$GREEN" "✅ $table → $trigger"
        else
            print_message "$RED" "❌ $table → TRIGGER MISSING"
            all_verified=0
        fi
    done

    if [ $all_verified -eq 1 ]; then
        print_message "$GREEN" "\n✅ All triggers verified successfully"
    else
        print_message "$RED" "\n❌ Some triggers are missing"
        exit 1
    fi
}

# Run Alembic migration (optional)
run_alembic_migration() {
    print_header "Running Alembic Migration (Optional)"

    if [ -d "alembic" ] && [ -f "alembic.ini" ]; then
        print_message "$BLUE" "Running alembic upgrade head..."
        if alembic upgrade head; then
            print_message "$GREEN" "✅ Alembic migration complete"
        else
            print_message "$YELLOW" "⚠️  Alembic migration had issues (may be expected if triggers already exist)"
        fi
    else
        print_message "$YELLOW" "⚠️  Alembic not configured, skipping"
    fi
}

# Restart backend (if running)
restart_backend() {
    print_header "Restarting Backend"

    # Check if backend is running
    if pgrep -f "uvicorn app.main:app" > /dev/null; then
        print_message "$BLUE" "Stopping existing backend process..."
        pkill -f "uvicorn app.main:app"
        sleep 2
        print_message "$GREEN" "✅ Backend stopped"
    else
        print_message "$YELLOW" "⚠️  Backend not running"
    fi

    print_message "$BLUE" "Starting backend..."
    nohup uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload > backend.log 2>&1 &
    sleep 3

    if pgrep -f "uvicorn app.main:app" > /dev/null; then
        print_message "$GREEN" "✅ Backend started (PID: $(pgrep -f 'uvicorn app.main:app'))"
    else
        print_message "$RED" "❌ Backend failed to start. Check backend.log"
        exit 1
    fi
}

# Run verification tests
run_tests() {
    print_header "Running Verification Tests"

    if [ -f "test_audit_immutability.py" ]; then
        print_message "$BLUE" "Running test suite..."
        if python3 test_audit_immutability.py; then
            print_message "$GREEN" "✅ All tests passed"
        else
            print_message "$RED" "❌ Some tests failed. Review output above."
            exit 1
        fi
    else
        print_message "$YELLOW" "⚠️  Test file not found, skipping tests"
    fi
}

# Main deployment flow
main() {
    print_header "🔒 IMMUTABLE AUDIT RECORD ENFORCEMENT - DEPLOYMENT"

    echo "This script will:"
    echo "  1. Check prerequisites"
    echo "  2. Apply base immutability migration (if needed)"
    echo "  3. Apply core audit table triggers"
    echo "  4. Verify trigger installation"
    echo "  5. Run Alembic migration (optional)"
    echo "  6. Restart backend"
    echo "  7. Run verification tests"
    echo ""
    read -p "Continue? (y/n) " -n 1 -r
    echo ""

    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        print_message "$YELLOW" "Deployment cancelled"
        exit 0
    fi

    check_prerequisites
    apply_base_migration
    apply_core_triggers
    verify_triggers
    run_alembic_migration
    restart_backend
    run_tests

    print_header "🎉 DEPLOYMENT COMPLETE"
    print_message "$GREEN" "✅ Immutable audit record enforcement is now active!"
    print_message "$GREEN" "✅ API endpoints available at http://localhost:8001/docs"
    print_message "$GREEN" "✅ Check the 'Audit Enforcement & Immutability' section"
    echo ""
    print_message "$BLUE" "📚 Documentation: AUDIT_ENFORCEMENT_IMPLEMENTATION.md"
    print_message "$BLUE" "🧪 Test script: ./test_audit_immutability.py"
    echo ""
}

# Run main function
main "$@"

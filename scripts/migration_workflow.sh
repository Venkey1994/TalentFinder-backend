#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_ROOT"

show_help() {
    cat << EOF
TalentFlow Migration Workflow

Usage: ./scripts/migration_workflow.sh [COMMAND] [OPTIONS]

Commands:
    generate <message>          Generate landlord migration with autogenerate
    generate-tenant <message>   Generate tenant migration with autogenerate
    status                      Show current migration status
    upgrade                     Apply all pending migrations
    downgrade [revision]        Downgrade to specific revision
    history                     Show migration history
    current                     Show current revision
    dry-run <message>          Generate SQL preview without creating migration

Examples:
    ./scripts/migration_workflow.sh generate "add user preferences"
    ./scripts/migration_workflow.sh generate-tenant "update tenant schema"
    ./scripts/migration_workflow.sh status
    ./scripts/migration_workflow.sh upgrade
    ./scripts/migration_workflow.sh dry-run "test changes"

Environment Variables:
    TENANT_DATABASE             Tenant database name (for tenant migrations)
    TENANT_SCHEMA              Tenant schema name (for tenant migrations)
EOF
}

case "${1:-}" in
    generate)
        if [ -z "$2" ]; then
            echo "Error: Message required"
            echo "Usage: ./scripts/migration_workflow.sh generate <message>"
            exit 1
        fi
        echo "🔄 Generating landlord migration..."
        python scripts/generate_migration.py "$2"
        ;;

    generate-tenant)
        if [ -z "$2" ]; then
            echo "Error: Message required"
            echo "Usage: ./scripts/migration_workflow.sh generate-tenant <message>"
            exit 1
        fi
        echo "🔄 Generating tenant migration..."
        python scripts/generate_migration.py "$2" --tenant
        ;;

    status)
        echo "📊 Current Migration Status:"
        echo ""
        echo "Landlord Database:"
        python -m alembic current
        echo ""
        echo "Pending migrations:"
        python -m alembic history --verbose
        ;;

    upgrade)
        echo "⬆️  Applying migrations..."
        python -m alembic upgrade head
        echo "✅ Migrations applied successfully"
        ;;

    downgrade)
        revision="${2:--1}"
        echo "⬇️  Downgrading to revision: $revision"
        python -m alembic downgrade "$revision"
        echo "✅ Downgrade complete"
        ;;

    history)
        echo "📜 Migration History:"
        python -m alembic history --verbose
        ;;

    current)
        echo "📍 Current Revision:"
        python -m alembic current --verbose
        ;;

    dry-run)
        if [ -z "$2" ]; then
            echo "Error: Message required"
            exit 1
        fi
        echo "🔍 Generating SQL preview..."
        python scripts/generate_migration.py "$2" --dry-run
        ;;

    help|--help|-h)
        show_help
        ;;

    *)
        echo "Unknown command: ${1:-}"
        echo ""
        show_help
        exit 1
        ;;
esac

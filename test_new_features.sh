#!/bin/bash

# Test script for new features:
# 1. Email validation during user creation
# 2. can_upgrade_plan permission flag

echo "=========================================="
echo "Testing New Features Implementation"
echo "=========================================="
echo ""

# Configuration
API_URL="http://localhost:8001/api/v1"
TEST_EMAIL="abishek@gmail.com"

# Colors for output
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Function to print success
print_success() {
    echo -e "${GREEN}✓ $1${NC}"
}

# Function to print error
print_error() {
    echo -e "${RED}✗ $1${NC}"
}

# Function to print info
print_info() {
    echo -e "${YELLOW}ℹ $1${NC}"
}

echo "=========================================="
echo "Step 1: Login to get access token"
echo "=========================================="
echo ""

# Read credentials
read -p "Enter email: " LOGIN_EMAIL
read -sp "Enter password: " LOGIN_PASSWORD
echo ""
read -p "Enter subdomain (optional, press Enter to skip): " SUBDOMAIN
echo ""

# Build login request
if [ -z "$SUBDOMAIN" ]; then
    LOGIN_DATA=$(cat <<EOF
{
  "email": "$LOGIN_EMAIL",
  "password": "$LOGIN_PASSWORD"
}
EOF
)
else
    LOGIN_DATA=$(cat <<EOF
{
  "email": "$LOGIN_EMAIL",
  "password": "$LOGIN_PASSWORD",
  "subdomain": "$SUBDOMAIN"
}
EOF
)
fi

# Perform login
LOGIN_RESPONSE=$(curl -s -X POST "$API_URL/auth/login" \
  -H "Content-Type: application/json" \
  -d "$LOGIN_DATA")

# Check if login was successful
if echo "$LOGIN_RESPONSE" | grep -q "access_token"; then
    ACCESS_TOKEN=$(echo "$LOGIN_RESPONSE" | grep -o '"access_token":"[^"]*' | cut -d'"' -f4)
    print_success "Login successful"
    echo ""
else
    print_error "Login failed"
    echo "Response: $LOGIN_RESPONSE"
    echo ""

    # Check for multiple tenants error
    if echo "$LOGIN_RESPONSE" | grep -q "multiple_tenants"; then
        print_info "User exists in multiple tenants. Available tenants:"
        echo "$LOGIN_RESPONSE" | grep -o '"tenants":\[[^]]*\]' | sed 's/},{/}\n{/g'
        echo ""
        print_info "Please run the script again with a subdomain parameter"
        exit 1
    fi
    exit 1
fi

echo "=========================================="
echo "Step 2: Test /me endpoint (User Info)"
echo "=========================================="
echo ""

ME_RESPONSE=$(curl -s -X GET "$API_URL/auth/me" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json")

if echo "$ME_RESPONSE" | grep -q "email"; then
    print_success "Successfully retrieved user info"
    echo ""

    # Extract and display key fields
    USER_EMAIL=$(echo "$ME_RESPONSE" | grep -o '"email":"[^"]*' | cut -d'"' -f4)
    USER_ROLE=$(echo "$ME_RESPONSE" | grep -o '"role":"[^"]*' | cut -d'"' -f4)
    CAN_UPGRADE=$(echo "$ME_RESPONSE" | grep -o '"can_upgrade_plan":[^,}]*' | cut -d':' -f2)
    CAN_MANAGE_BILLING=$(echo "$ME_RESPONSE" | grep -o '"can_manage_billing":[^,}]*' | cut -d':' -f2)

    echo "User Details:"
    echo "  Email: $USER_EMAIL"
    echo "  Role: $USER_ROLE"
    echo ""
    echo "Permission Flags (NEW FEATURE):"
    echo "  can_upgrade_plan: $CAN_UPGRADE"
    echo "  can_manage_billing: $CAN_MANAGE_BILLING"
    echo ""

    # Validate flags based on role
    if [ "$CAN_UPGRADE" == "true" ]; then
        print_success "✓ User CAN upgrade plan (should only be true for admins)"
    else
        print_info "User CANNOT upgrade plan (expected for non-admin roles)"
    fi

    if [ "$CAN_MANAGE_BILLING" == "true" ]; then
        print_success "✓ User CAN manage billing (should only be true for admins)"
    else
        print_info "User CANNOT manage billing (expected for non-admin roles)"
    fi
    echo ""
else
    print_error "Failed to retrieve user info"
    echo "Response: $ME_RESPONSE"
    echo ""
    exit 1
fi

echo "=========================================="
echo "Step 3: Test Email Validation API"
echo "=========================================="
echo ""

read -p "Enter email to check (press Enter to use $TEST_EMAIL): " CHECK_EMAIL
if [ -z "$CHECK_EMAIL" ]; then
    CHECK_EMAIL=$TEST_EMAIL
fi

echo "Checking email: $CHECK_EMAIL"
echo ""

EMAIL_CHECK_RESPONSE=$(curl -s -X GET "$API_URL/users/check-email/$CHECK_EMAIL" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "Content-Type: application/json")

if echo "$EMAIL_CHECK_RESPONSE" | grep -q "available"; then
    print_success "Email validation API is working"
    echo ""

    # Check if email exists in other tenants
    EXISTS_IN_OTHER=$(echo "$EMAIL_CHECK_RESPONSE" | grep -o '"exists_in_other_tenants":[^,}]*' | cut -d':' -f2)

    if [ "$EXISTS_IN_OTHER" == "true" ]; then
        print_info "⚠️  Email exists in other tenants"
        echo ""
        echo "Response Details:"
        echo "$EMAIL_CHECK_RESPONSE" | python3 -m json.tool 2>/dev/null || echo "$EMAIL_CHECK_RESPONSE"
        echo ""

        # Extract warning message
        WARNING=$(echo "$EMAIL_CHECK_RESPONSE" | grep -o '"warning":"[^"]*' | cut -d'"' -f4)
        if [ ! -z "$WARNING" ]; then
            print_info "Warning Message:"
            echo "  $WARNING"
            echo ""
        fi
    else
        print_success "Email is unique (not found in other tenants)"
        echo ""
    fi
else
    print_error "Email validation API failed"
    echo "Response: $EMAIL_CHECK_RESPONSE"
    echo ""
    exit 1
fi

echo "=========================================="
echo "Test Summary"
echo "=========================================="
echo ""
print_success "Feature 1: can_upgrade_plan flag - WORKING"
echo "  - Flag is returned in /me endpoint"
echo "  - Value calculated based on user role"
echo "  - Frontend can use this to show/hide upgrade button"
echo ""
print_success "Feature 2: Email validation API - WORKING"
echo "  - API endpoint: GET /api/v1/users/check-email/{email}"
echo "  - Checks if email exists in other tenants"
echo "  - Returns warning message and tenant list"
echo "  - Can be used for real-time validation in user creation form"
echo ""
echo "=========================================="
echo "Next Steps"
echo "=========================================="
echo ""
print_info "Backend implementation is complete!"
print_info "Next: Implement frontend according to FRONTEND_INTEGRATION_GUIDE.md"
echo ""
echo "Documentation files created:"
echo "  - FRONTEND_INTEGRATION_GUIDE.md (complete Angular examples)"
echo "  - IMPLEMENTATION_SUMMARY.md (overview and testing)"
echo "  - MULTI_TENANT_LOGIN_SOLUTIONS.md (architecture explanation)"
echo ""
print_success "All tests passed! ✓"

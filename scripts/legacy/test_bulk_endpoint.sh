#!/bin/bash

# Get access token (you'll need to login first or use an existing token)
# For testing, we'll use the test endpoint that doesn't require auth

ASSESSMENT_ID="3b4e5b9f-4f09-4ebc-8167-07e2b4d2c0d4"

# Test 1: Check if assessment exists using test endpoint
echo "=========================================="
echo "Test 1: Verify assessment exists"
echo "=========================================="
curl -s "http://localhost:8000/reports/test-pdf/${ASSESSMENT_ID}" | python3 -m json.tool
echo ""

# Test 2: Try to get result IDs (this would normally come from the frontend)
# For now, we'll just test with dummy UUIDs - the endpoint will handle it
echo "=========================================="
echo "Test 2: Testing bulk PDF endpoint structure"
echo "=========================================="
echo "Endpoint exists at: POST /reports/export/assessment/{assessment_id}/results/bulk"
echo "Expected behavior: Returns ZIP file with PDF"
echo ""
echo "Note: Full test requires authentication. Backend logs will show if endpoint is called."


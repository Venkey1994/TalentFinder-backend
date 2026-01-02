"""
Test script for Assessment Invitation API (simulates UI call)
"""
import asyncio
import httpx
import sys

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE_URL = "http://localhost:8001/api/v1"

# Test credentials
TEST_EMAIL = "sudharsanp@xmediasolutions.in"
TEST_PASSWORD = "Solution@456"

# Candidate to invite
CANDIDATE_NAME = "Venkat"
CANDIDATE_EMAIL = "venkatesang@xmediasolutions.in"

async def test_invite():
    async with httpx.AsyncClient(timeout=60.0) as client:
        print("=" * 60)
        print("TESTING ASSESSMENT INVITATION API")
        print("=" * 60)

        # 1. Login
        print("\n[1] Logging in...")
        login_response = await client.post(
            f"{BASE_URL}/auth/login",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
        )

        if login_response.status_code != 200:
            print(f"Login failed: {login_response.status_code}")
            print(login_response.text)
            return

        login_data = login_response.json()
        token = login_data.get("tokens", {}).get("access_token")
        print(f"Logged in as: {login_data.get('user', {}).get('email')}")

        headers = {"Authorization": f"Bearer {token}"}

        # 2. Get assessments
        print("\n[2] Fetching assessments...")
        assessments_response = await client.get(
            f"{BASE_URL}/assessments?page_size=10",
            headers=headers
        )

        if assessments_response.status_code != 200:
            print(f"Failed to fetch assessments: {assessments_response.status_code}")
            print(assessments_response.text)
            return

        assessments_data = assessments_response.json()
        assessments = assessments_data.get("items", [])

        if not assessments:
            print("No assessments found!")
            return

        # Use the first active assessment
        assessment = None
        for a in assessments:
            if a.get("status") == "Active":
                assessment = a
                break

        if not assessment:
            assessment = assessments[0]

        assessment_id = assessment["id"]
        print(f"Using assessment: {assessment['title']} (ID: {assessment_id})")

        # 3. Send invitation
        print(f"\n[3] Sending invitation to {CANDIDATE_NAME} ({CANDIDATE_EMAIL})...")
        invite_response = await client.post(
            f"{BASE_URL}/assessments/{assessment_id}/invite",
            json={
                "candidate_name": CANDIDATE_NAME,
                "candidate_email": CANDIDATE_EMAIL
            },
            headers=headers
        )

        if invite_response.status_code not in [200, 201]:
            print(f"Invitation failed: {invite_response.status_code}")
            print(invite_response.text)
            return

        invite_data = invite_response.json()
        print("\n" + "=" * 60)
        print("INVITATION SENT SUCCESSFULLY!")
        print("=" * 60)
        print(f"ID: {invite_data.get('id')}")
        print(f"Assessment: {invite_data.get('assessment_title')}")
        print(f"Candidate: {invite_data.get('candidate_name')}")
        print(f"Email: {invite_data.get('candidate_email')}")
        print(f"Status: {invite_data.get('status')}")
        print(f"Sent At: {invite_data.get('sent_at')}")
        print(f"Expires At: {invite_data.get('expires_at')}")
        print(f"Invitation Link: {invite_data.get('invitation_link')}")
        print("=" * 60)
        print(f"\nPlease check inbox of: {CANDIDATE_EMAIL}")

if __name__ == "__main__":
    asyncio.run(test_invite())

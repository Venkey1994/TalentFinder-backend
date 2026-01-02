"""
Test script for Assessment API endpoints
"""
import asyncio
import httpx
import json
import sys

# Fix Windows console encoding
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE_URL = "http://localhost:8001/api/v1"

# Test credentials
TEST_EMAIL = "sudharsanp@xmediasolutions.in"
TEST_PASSWORD = "Solution@456"


async def test_assessments():
    async with httpx.AsyncClient(timeout=60.0) as client:
        print("=" * 60)
        print("ASSESSMENT API TEST")
        print("=" * 60)

        # 1. Login to get token
        print("\n[1] Logging in...")
        login_response = await client.post(
            f"{BASE_URL}/auth/login",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
        )

        if login_response.status_code != 200:
            print(f"❌ Login failed: {login_response.status_code}")
            print(f"Response: {login_response.text}")
            print("\n⚠️  Please update TEST_EMAIL and TEST_PASSWORD with valid credentials")
            return

        login_data = login_response.json()
        token = login_data.get("tokens", {}).get("access_token")
        print(f"✅ Login successful! User: {login_data.get('user', {}).get('email')}")

        headers = {"Authorization": f"Bearer {token}"}

        # 2. Get list of JDs to use for assessment creation
        print("\n[2] Fetching Job Descriptions...")
        jd_response = await client.get(f"{BASE_URL}/jd", headers=headers)

        if jd_response.status_code != 200:
            print(f"❌ Failed to fetch JDs: {jd_response.status_code}")
            print(f"Response: {jd_response.text}")
            return

        jd_data = jd_response.json()
        jds = jd_data.get("items", [])

        if not jds:
            print("❌ No Job Descriptions found. Please create a JD first.")
            return

        jd_id = str(jds[0]["id"])
        print(f"✅ Found {len(jds)} JDs. Using JD: {jds[0]['title']} ({jd_id})")

        # 3. List existing assessments
        print("\n[3] Listing existing assessments...")
        list_response = await client.get(
            f"{BASE_URL}/assessments?page_size=10",
            headers=headers
        )

        if list_response.status_code != 200:
            print(f"❌ List assessments failed: {list_response.status_code}")
            print(f"Response: {list_response.text}")
        else:
            list_data = list_response.json()
            print(f"✅ Found {list_data.get('total', 0)} assessments")

        # 4. Create a new assessment
        print("\n[4] Creating new assessment...")
        create_payload = {
            "jd_id": jd_id,
            "title": "Test Assessment - API Test",
            "description": "This is a test assessment created via API",
            "hr_enabled": True,
            "hr_percentage": 20,
            "hr_topics": ["Communication", "Teamwork"],
            "technical_enabled": True,
            "technical_percentage": 60,
            "technical_topics": ["Python", "FastAPI"],
            "coding_enabled": True,
            "coding_percentage": 20,
            "coding_topics": ["Algorithms"],
            "coding_languages": ["python"]
        }

        create_response = await client.post(
            f"{BASE_URL}/assessments",
            json=create_payload,
            headers=headers
        )

        if create_response.status_code not in [200, 201]:
            print(f"❌ Create assessment failed: {create_response.status_code}")
            print(f"Response: {create_response.text}")
            return

        assessment = create_response.json()
        assessment_id = assessment["id"]
        print(f"✅ Assessment created successfully!")
        print(f"   ID: {assessment_id}")
        print(f"   Title: {assessment['title']}")
        print(f"   Status: {assessment['status']}")
        print(f"   JD Title: {assessment['jd_title']}")

        # 5. Get single assessment
        print("\n[5] Fetching single assessment...")
        get_response = await client.get(
            f"{BASE_URL}/assessments/{assessment_id}",
            headers=headers
        )

        if get_response.status_code != 200:
            print(f"❌ Get assessment failed: {get_response.status_code}")
            print(f"Response: {get_response.text}")
        else:
            get_data = get_response.json()
            print(f"✅ Assessment fetched: {get_data['title']}")

        # 6. Update assessment
        print("\n[6] Updating assessment...")
        update_payload = {
            "title": "Test Assessment - Updated via API",
            "description": "Updated description"
        }

        update_response = await client.put(
            f"{BASE_URL}/assessments/{assessment_id}",
            json=update_payload,
            headers=headers
        )

        if update_response.status_code != 200:
            print(f"❌ Update assessment failed: {update_response.status_code}")
            print(f"Response: {update_response.text}")
        else:
            updated = update_response.json()
            print(f"✅ Assessment updated: {updated['title']}")

        # 7. Publish assessment
        print("\n[7] Publishing assessment...")
        publish_response = await client.post(
            f"{BASE_URL}/assessments/{assessment_id}/publish",
            headers=headers
        )

        if publish_response.status_code != 200:
            print(f"❌ Publish assessment failed: {publish_response.status_code}")
            print(f"Response: {publish_response.text}")
        else:
            published = publish_response.json()
            print(f"✅ Assessment published! Status: {published['status']}")

        # 8. Try to delete published assessment (should fail)
        print("\n[8] Trying to delete published assessment (should fail)...")
        delete_response = await client.delete(
            f"{BASE_URL}/assessments/{assessment_id}",
            headers=headers
        )

        if delete_response.status_code == 204:
            print("⚠️  Published assessment was deleted (unexpected)")
        elif delete_response.status_code == 400:
            print("✅ Cannot delete published assessment (expected behavior)")
        else:
            print(f"Response: {delete_response.status_code} - {delete_response.text}")

        # 9. Create another assessment to test delete
        print("\n[9] Creating another assessment for delete test...")
        create_response2 = await client.post(
            f"{BASE_URL}/assessments",
            json={
                "jd_id": jd_id,
                "title": "Test Assessment - To Delete",
                "hr_enabled": True,
                "hr_percentage": 30,
                "technical_enabled": True,
                "technical_percentage": 70,
                "coding_enabled": False,
                "coding_percentage": 0,
            },
            headers=headers
        )

        if create_response2.status_code not in [200, 201]:
            print(f"❌ Create failed: {create_response2.status_code}")
            print(f"Response: {create_response2.text}")
        else:
            assessment2 = create_response2.json()
            assessment2_id = assessment2["id"]
            print(f"✅ Created assessment: {assessment2['title']} (ID: {assessment2_id})")

            # 10. Delete the draft assessment
            print("\n[10] Deleting draft assessment...")
            delete_response2 = await client.delete(
                f"{BASE_URL}/assessments/{assessment2_id}",
                headers=headers
            )

            if delete_response2.status_code == 204:
                print("✅ Draft assessment deleted successfully!")
            else:
                print(f"❌ Delete failed: {delete_response2.status_code}")
                print(f"Response: {delete_response2.text}")

        print("\n" + "=" * 60)
        print("TEST COMPLETE")
        print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_assessments())

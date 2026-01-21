"""
Location validation utility for JD extraction.

This module provides case-sensitive location matching against a predefined
list of valid locations. The list matches the frontend dropdown options.
"""

from typing import List, Dict, Any, Optional

# Predefined location list matching the frontend dropdown options
# Format: "City, State" or special values like "Delhi NCR", "Remote - India", etc.
PREDEFINED_LOCATIONS = [
    # Maharashtra
    "Mumbai, Maharashtra",
    "Pune, Maharashtra",
    "Navi Mumbai, Maharashtra",
    "Thane, Maharashtra",
    "Nagpur, Maharashtra",

    # Karnataka
    "Bangalore, Karnataka",
    "Mysore, Karnataka",
    "Mangalore, Karnataka",

    # Tamil Nadu
    "Chennai, Tamil Nadu",
    "Coimbatore, Tamil Nadu",

    # Delhi NCR
    "Delhi NCR",
    "Gurgaon, Haryana",
    "Noida, Uttar Pradesh",

    # Telangana
    "Hyderabad, Telangana",

    # West Bengal
    "Kolkata, West Bengal",

    # Gujarat
    "Ahmedabad, Gujarat",
    "Surat, Gujarat",
    "Vadodara, Gujarat",

    # Haryana
    "Chandigarh",

    # Uttar Pradesh
    "Lucknow, Uttar Pradesh",

    # Rajasthan
    "Jaipur, Rajasthan",

    # Kerala
    "Kochi, Kerala",
    "Thiruvananthapuram, Kerala",

    # Madhya Pradesh
    "Indore, Madhya Pradesh",
    "Bhopal, Madhya Pradesh",

    # Andhra Pradesh
    "Visakhapatnam, Andhra Pradesh",

    # Odisha
    "Bhubaneswar, Odisha",

    # Remote/Hybrid options (these should NOT be mapped as physical locations)
    # They are handled separately via work_mode field
    # "Remote - India",
    # "Remote - Anywhere",
    # "Hybrid - Flexible",
]

# City-only lookup for case-sensitive matching
# Maps city names to their full "City, State" format
CITY_TO_LOCATION_MAP = {
    "Mumbai": "Mumbai, Maharashtra",
    "Pune": "Pune, Maharashtra",
    "Navi Mumbai": "Navi Mumbai, Maharashtra",
    "Thane": "Thane, Maharashtra",
    "Nagpur": "Nagpur, Maharashtra",
    "Bangalore": "Bangalore, Karnataka",
    "Bengaluru": "Bangalore, Karnataka",  # Alternate name
    "Mysore": "Mysore, Karnataka",
    "Mysuru": "Mysore, Karnataka",  # Alternate name
    "Mangalore": "Mangalore, Karnataka",
    "Mangaluru": "Mangalore, Karnataka",  # Alternate name
    "Chennai": "Chennai, Tamil Nadu",
    "Coimbatore": "Coimbatore, Tamil Nadu",
    "Delhi": "Delhi NCR",
    "Delhi NCR": "Delhi NCR",
    "New Delhi": "Delhi NCR",
    "Gurgaon": "Gurgaon, Haryana",
    "Gurugram": "Gurgaon, Haryana",  # Alternate name
    "Noida": "Noida, Uttar Pradesh",
    "Hyderabad": "Hyderabad, Telangana",
    "Kolkata": "Kolkata, West Bengal",
    "Ahmedabad": "Ahmedabad, Gujarat",
    "Surat": "Surat, Gujarat",
    "Vadodara": "Vadodara, Gujarat",
    "Chandigarh": "Chandigarh",
    "Lucknow": "Lucknow, Uttar Pradesh",
    "Jaipur": "Jaipur, Rajasthan",
    "Kochi": "Kochi, Kerala",
    "Cochin": "Kochi, Kerala",  # Alternate name
    "Thiruvananthapuram": "Thiruvananthapuram, Kerala",
    "Trivandrum": "Thiruvananthapuram, Kerala",  # Alternate name
    "Indore": "Indore, Madhya Pradesh",
    "Bhopal": "Bhopal, Madhya Pradesh",
    "Visakhapatnam": "Visakhapatnam, Andhra Pradesh",
    "Vizag": "Visakhapatnam, Andhra Pradesh",  # Alternate name
    "Bhubaneswar": "Bhubaneswar, Odisha",
}

# Values that should be excluded (not valid physical locations)
EXCLUDED_LOCATION_VALUES = [
    "Remote",
    "remote",
    "REMOTE",
    "Remote - India",
    "Remote - Anywhere",
    "Hybrid",
    "hybrid",
    "HYBRID",
    "Hybrid - Flexible",
    "Work from Home",
    "WFH",
    "Anywhere",
    "Any",
    "Any Location",
]


def validate_location(location_city: Optional[str]) -> Optional[str]:
    """
    Validate a location against the predefined list using case-sensitive matching.

    Args:
        location_city: The city name extracted from JD (can be just city or "City, State")

    Returns:
        The matched predefined location string if found, None otherwise.

    Notes:
        - Uses case-sensitive matching
        - Matches city name against CITY_TO_LOCATION_MAP
        - Returns None if location is in EXCLUDED_LOCATION_VALUES
        - Returns None if no match is found in the predefined list
    """
    if not location_city:
        return None

    # Strip whitespace
    location_city = location_city.strip()

    # Check if this is an excluded value (Remote, Hybrid, etc.)
    if location_city in EXCLUDED_LOCATION_VALUES:
        return None

    # Check for case-insensitive excluded values (to be safe)
    if location_city.lower() in [v.lower() for v in EXCLUDED_LOCATION_VALUES]:
        return None

    # First try exact match in predefined locations
    if location_city in PREDEFINED_LOCATIONS:
        return location_city

    # Try city-only match (case-sensitive)
    if location_city in CITY_TO_LOCATION_MAP:
        return CITY_TO_LOCATION_MAP[location_city]

    # Try to extract city from "City, State" format
    if ", " in location_city:
        city_part = location_city.split(", ")[0].strip()
        if city_part in CITY_TO_LOCATION_MAP:
            return CITY_TO_LOCATION_MAP[city_part]

    # No match found - return None (location not in predefined list)
    return None


def validate_locations_list(
    extracted_locations: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    Validate a list of extracted locations against the predefined list.

    Args:
        extracted_locations: List of location dicts with 'city', 'state', 'country' keys

    Returns:
        Filtered list containing only valid locations that exist in the predefined list.

    Notes:
        - Uses case-sensitive matching
        - Removes any "Remote" or similar non-physical locations
        - Returns empty list if no valid locations found
    """
    validated_locations = []

    for loc in extracted_locations:
        if not loc:
            continue

        city = loc.get("city", "")
        state = loc.get("state", "")

        # Skip if this is a Remote/Hybrid type location
        if city and city.lower() in ["remote", "hybrid", "anywhere", "wfh", "work from home"]:
            continue

        # Try to match the city
        matched_location = None

        # First try "City, State" format if both are present
        if city and state:
            full_location = f"{city}, {state}"
            matched_location = validate_location(full_location)

        # If not matched, try just the city
        if not matched_location and city:
            matched_location = validate_location(city)

        if matched_location:
            # Parse the matched location back to city and state
            if ", " in matched_location:
                parts = matched_location.split(", ", 1)
                validated_city = parts[0]
                validated_state = parts[1] if len(parts) > 1 else ""
            else:
                validated_city = matched_location
                validated_state = ""

            validated_locations.append({
                "city": validated_city,
                "state": validated_state,
                "country": loc.get("country", "India") if validated_state else "",
            })

    return validated_locations


def is_valid_location(location_city: Optional[str]) -> bool:
    """
    Check if a location exists in the predefined list.

    Args:
        location_city: The city name to check

    Returns:
        True if the location is valid, False otherwise.
    """
    return validate_location(location_city) is not None

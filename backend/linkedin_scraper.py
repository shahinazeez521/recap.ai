import requests
import time
from backend.config import config

APIFY_BASE = "https://api.apify.com/v2"
SEARCH_ACTOR = "harvestapi~linkedin-profile-search"
PROFILE_ACTOR = "harvestapi~linkedin-profile-scraper"

def _headers():
    return {"Content-Type": "application/json"}

def _token():
    return config.APIFY_API_TOKEN

def search_linkedin_people(position, location, experience_level="3"):
    """Start a LinkedIn people search via Apify."""
    if not _token():
        return {"error": "Apify API token not configured"}, None
    
    url = f"{APIFY_BASE}/acts/{SEARCH_ACTOR}/runs?token={_token()}"
    payload = {
        "autoQuerySegmentation": False,
        "locations": [location],
        "maxItems": 5,
        "profileScraperMode": "Short",
        "recentlyChangedJobs": False,
        "searchQuery": position,
        "yearsOfExperienceIds": [experience_level]
    }
    resp = requests.post(url, json=payload, timeout=30)
    if resp.status_code in (200, 201):
        data = resp.json()
        return {"run_id": data.get('data', {}).get('id'), "status": "started"}, data
    return {"error": f"Failed to start search: {resp.text}"}, None

def check_run_status(actor, run_id=None):
    """Check the status of an Apify run."""
    if run_id:
        url = f"{APIFY_BASE}/acts/{actor}/runs/{run_id}?token={_token()}"
    else:
        url = f"{APIFY_BASE}/acts/{actor}/runs?token={_token()}"
    resp = requests.get(url, timeout=15)
    if resp.status_code == 200:
        data = resp.json()
        if run_id:
            return data.get('data', {}).get('status')
        items = data.get('data', {}).get('items', [])
        return items[0].get('status') if items else 'UNKNOWN'
    return 'ERROR'

def get_search_results():
    """Get results from the last LinkedIn search run."""
    url = f"{APIFY_BASE}/acts/{SEARCH_ACTOR}/runs/last/dataset/items?token={_token()}"
    resp = requests.get(url, timeout=15)
    if resp.status_code == 200:
        return resp.json()
    return []

def scrape_profiles(profile_urls):
    """Scrape full profile details from LinkedIn URLs."""
    if not _token():
        return {"error": "Apify API token not configured"}, None
    
    url = f"{APIFY_BASE}/acts/{PROFILE_ACTOR}/runs?token={_token()}"
    payload = {
        "profileScraperMode": "Profile details",
        "queries": profile_urls
    }
    resp = requests.post(url, json=payload, timeout=30)
    if resp.status_code in (200, 201):
        return {"status": "scraping_started"}, resp.json()
    return {"error": f"Failed to start scrape: {resp.text}"}, None

def get_profile_results():
    """Get results from the last profile scraping run."""
    url = f"{APIFY_BASE}/acts/{PROFILE_ACTOR}/runs/last/dataset/items?token={_token()}"
    resp = requests.get(url, timeout=15)
    if resp.status_code == 200:
        return resp.json()
    return []

def parse_apify_profile(raw_profile):
    """Convert Apify LinkedIn profile to our standard format."""
    return {
        'name': f"{raw_profile.get('firstName', '')} {raw_profile.get('lastName', '')}".strip(),
        'first_name': raw_profile.get('firstName', ''),
        'last_name': raw_profile.get('lastName', ''),
        'headline': raw_profile.get('headline', ''),
        'location': raw_profile.get('location', {}).get('linkedinText', '') if isinstance(raw_profile.get('location'), dict) else raw_profile.get('location', ''),
        'about': raw_profile.get('about', ''),
        'linkedin_url': raw_profile.get('linkedinUrl', ''),
        'profile_image': raw_profile.get('profilePicture', ''),
        'experience': [
            {
                'position': e.get('position', ''),
                'company': e.get('companyName', ''),
                'duration': e.get('duration', ''),
                'description': e.get('description', '')
            }
            for e in raw_profile.get('experience', [])
        ],
        'education': [
            {
                'school': e.get('schoolName', ''),
                'degree': e.get('degree', ''),
                'field': e.get('fieldOfStudy', ''),
                'period': e.get('period', '')
            }
            for e in raw_profile.get('education', [])
        ],
        'skills': [s.get('name', s) if isinstance(s, dict) else s for s in raw_profile.get('skills', [])],
        'certifications': [c.get('title', '') for c in raw_profile.get('certifications', [])],
        'email': raw_profile.get('email', '')
    }

def get_mock_profiles(position, location):
    """Return mock profiles for demo/testing when Apify is not configured."""
    return [
        {
            'name': 'Alex Johnson', 'first_name': 'Alex', 'last_name': 'Johnson',
            'headline': f'Senior {position} at TechCorp', 'location': location,
            'about': f'Experienced {position} with 5+ years in the industry.',
            'linkedin_url': 'https://linkedin.com/in/alexjohnson',
            'profile_image': '', 'email': 'alex@example.com',
            'experience': [{'position': f'Senior {position}', 'company': 'TechCorp', 'duration': '3 years', 'description': 'Led multiple projects'}],
            'education': [{'school': 'MIT', 'degree': 'B.Sc.', 'field': 'Computer Science', 'period': '2015-2019'}],
            'skills': ['Python', 'Machine Learning', 'TensorFlow', 'Docker'],
            'certifications': ['AWS Certified Solutions Architect']
        },
        {
            'name': 'Sarah Chen', 'first_name': 'Sarah', 'last_name': 'Chen',
            'headline': f'{position} Lead at InnovateCo', 'location': location,
            'about': f'Passionate {position} professional with startup experience.',
            'linkedin_url': 'https://linkedin.com/in/sarahchen',
            'profile_image': '', 'email': 'sarah@example.com',
            'experience': [{'position': f'{position} Lead', 'company': 'InnovateCo', 'duration': '4 years', 'description': 'Built AI systems'}],
            'education': [{'school': 'Stanford', 'degree': 'M.Sc.', 'field': 'AI', 'period': '2017-2019'}],
            'skills': ['Python', 'Deep Learning', 'NLP', 'Kubernetes'],
            'certifications': ['Google Cloud Professional']
        }
    ]

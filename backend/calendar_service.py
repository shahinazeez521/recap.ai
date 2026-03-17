from backend.config import config
from datetime import datetime

try:
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    GOOGLE_AVAILABLE = True
except ImportError:
    GOOGLE_AVAILABLE = False

SCOPES = ['https://www.googleapis.com/auth/calendar']

def _get_service():
    if not GOOGLE_AVAILABLE or not config.GOOGLE_CALENDAR_CREDENTIALS_FILE:
        return None
    try:
        creds = service_account.Credentials.from_service_account_file(
            config.GOOGLE_CALENDAR_CREDENTIALS_FILE, scopes=SCOPES
        )
        return build('calendar', 'v3', credentials=creds)
    except Exception as e:
        print(f"Calendar service error: {e}")
        return None

def schedule_interview(candidate_name, candidate_email, position, date, start_time, end_time, meeting_type="online"):
    """Create a Google Calendar event for an interview."""
    service = _get_service()
    
    # Build datetime strings
    try:
        start_dt = datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M").isoformat()
        end_dt = datetime.strptime(f"{date} {end_time}", "%Y-%m-%d %H:%M").isoformat()
    except ValueError:
        start_dt = f"{date}T{start_time}:00"
        end_dt = f"{date}T{end_time}:00"

    event_body = {
        'summary': f"Interview with {candidate_name} – {position} Role",
        'description': f"""
Interview Details:
• Candidate: {candidate_name}
• Position: {position}
• Type: {meeting_type.title()}

This interview has been scheduled by {config.RECRUITER_NAME} at {config.COMPANY_NAME}.
        """.strip(),
        'start': {'dateTime': start_dt, 'timeZone': 'UTC'},
        'end': {'dateTime': end_dt, 'timeZone': 'UTC'},
        'attendees': [
            {'email': candidate_email},
            {'email': config.COMPANY_EMAIL}
        ],
        'reminders': {
            'useDefault': False,
            'overrides': [
                {'method': 'email', 'minutes': 24 * 60},
                {'method': 'popup', 'minutes': 30}
            ]
        },
        'conferenceData': {
            'createRequest': {'requestId': f"interview-{candidate_email}-{date}"}
        } if meeting_type == 'online' else {}
    }
    
    if not service:
        # Return mock event for demo
        return {
            'id': f"mock-event-{candidate_email}",
            'htmlLink': 'https://calendar.google.com/calendar/event?mock=true',
            'summary': event_body['summary'],
            'status': 'confirmed',
            'mock': True
        }
    
    try:
        event = service.events().insert(
            calendarId='primary',
            body=event_body,
            conferenceDataVersion=1 if meeting_type == 'online' else 0,
            sendUpdates='all'
        ).execute()
        return event
    except Exception as e:
        print(f"Calendar event error: {e}")
        return {'error': str(e)}

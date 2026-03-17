import os
import sys
import json
import logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, request, jsonify, send_from_directory

from backend.config import config
from backend import job_manager, candidates_manager, cv_parser, ai_evaluator
from backend import linkedin_scraper, google_sheets_service, google_drive_service
from backend import calendar_service, call_service, email_listener
from backend import availability_manager, interview_scheduler

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

app = Flask(__name__, static_folder='static', template_folder='frontend')
app.secret_key = config.SECRET_KEY

@app.after_request
def add_cors(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    return response

@app.route('/')
def index():
    return send_from_directory('frontend', 'dashboard.html')

@app.route('/<path:filename>.html')
def serve_html(filename):
    return send_from_directory('frontend', f'{filename}.html')

@app.route('/static/<path:path>')
def serve_static(path):
    return send_from_directory('static', path)

# ── Dashboard ──────────────────────────────────────────────────────────────────

@app.route('/api/dashboard/stats')
def dashboard_stats():
    stats = candidates_manager.get_stats()
    stats['scheduler_running'] = interview_scheduler.is_running()
    stats['email_listener_running'] = email_listener.is_running()
    return jsonify(stats)

@app.route('/api/dashboard/recent')
def recent_activity():
    return jsonify(candidates_manager.get_recent_activity(10))

@app.route('/api/dashboard/upcoming-interviews')
def upcoming_interviews_api():
    return jsonify(availability_manager.get_upcoming_interviews(10))

@app.route('/api/dashboard/completed-calls')
def completed_calls():
    candidates = candidates_manager.get_all_candidates()
    completed = [c for c in candidates if c.get('interview_completed')]
    completed.sort(key=lambda c: c.get('interview_date', ''), reverse=True)
    return jsonify(completed)

# ── Jobs ───────────────────────────────────────────────────────────────────────

@app.route('/api/jobs', methods=['GET'])
def get_jobs():
    return jsonify(job_manager.get_all_jobs())

@app.route('/api/jobs', methods=['POST'])
def create_job():
    data = request.json
    if not data or not data.get('title'):
        return jsonify({'error': 'Job title is required'}), 400
    skills = data.get('skills', [])
    if isinstance(skills, str):
        skills = [s.strip() for s in skills.split(',') if s.strip()]
    data['skills'] = skills
    job = job_manager.create_job(data)
    announcement = job_manager.generate_job_announcement(job)
    return jsonify({'job': job, 'announcement': announcement})

@app.route('/api/jobs/<job_id>/status', methods=['PUT'])
def update_job_status(job_id):
    job_manager.update_job_status(job_id, request.json.get('status', 'open'))
    return jsonify({'success': True})

# ── Candidates ─────────────────────────────────────────────────────────────────

@app.route('/api/candidates', methods=['GET'])
def get_candidates():
    return jsonify(candidates_manager.get_all_candidates())

@app.route('/api/candidates/<cid>', methods=['GET'])
def get_candidate(cid):
    c = candidates_manager.get_candidate_by_id(cid)
    if not c:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(c)

@app.route('/api/candidates/upload', methods=['POST'])
def upload_cv():
    if 'cv' not in request.files:
        return jsonify({'error': 'No CV file uploaded'}), 400
    file = request.files['cv']
    file_bytes = file.read()
    parsed = cv_parser.parse_cv(file_bytes=file_bytes)
    if not parsed:
        return jsonify({'error': 'Could not parse CV'}), 400
    drive_url = google_drive_service.upload_cv(file_bytes, file.filename, parsed.get('email', 'unknown'))
    open_jobs = job_manager.get_open_jobs()
    if not open_jobs:
        return jsonify({'error': 'No open positions available'}), 400
    evaluation = ai_evaluator.evaluate_candidate(parsed.get('raw_text', ''), open_jobs)
    if not evaluation:
        return jsonify({'error': 'AI evaluation failed'}), 500
    candidate = candidates_manager.save_candidate(evaluation, drive_url, file.filename)
    candidate_id = candidate['id']
    google_sheets_service.save_candidate_to_sheet(candidate)
    auto_booking = None
    status = evaluation.get('fit_score', {}).get('breakdown', {}).get('Status', '')
    if status == 'appoint':
        cand_info = evaluation.get('candidate', {})
        name = f"{cand_info.get('first_name','')} {cand_info.get('last_name','')}".strip()
        auto_booking = availability_manager.find_and_book_next_slot(
            candidate_id=candidate_id, candidate_name=name,
            position=evaluation.get('selected_position', {}).get('position_name', ''),
            candidate_email=cand_info.get('email', '')
        )
        if auto_booking:
            candidates_manager.update_candidate(candidate_id, {
                'interview_scheduled': True,
                'interview_date': auto_booking['date'],
                'interview_time': auto_booking['start_time'],
                'booking_id': auto_booking['id'],
                'calendar_event_id': auto_booking.get('calendar_event_id', '')
            })
    return jsonify({'success': True, 'candidate': candidates_manager.get_candidate_by_id(candidate_id), 'auto_booking': auto_booking})

# ── Availability ───────────────────────────────────────────────────────────────

@app.route('/api/availability/slots', methods=['GET'])
def get_slots():
    return jsonify(availability_manager.get_weekly_slots())

@app.route('/api/availability/slots', methods=['POST'])
def add_slot():
    data = request.json
    slot = availability_manager.add_slot(
        day_of_week=int(data['day_of_week']),
        start_time=data['start_time'],
        end_time=data['end_time'],
        duration_minutes=int(data.get('duration_minutes', 60))
    )
    return jsonify(slot)

@app.route('/api/availability/slots/<slot_id>', methods=['DELETE'])
def delete_slot(slot_id):
    availability_manager.remove_slot(slot_id)
    return jsonify({'success': True})

@app.route('/api/availability/slots/<slot_id>/toggle', methods=['PUT'])
def toggle_slot(slot_id):
    availability_manager.toggle_slot(slot_id, request.json.get('active', True))
    return jsonify({'success': True})

@app.route('/api/availability/booked', methods=['GET'])
def get_booked():
    return jsonify(availability_manager.get_booked_slots())

@app.route('/api/availability/upcoming', methods=['GET'])
def get_upcoming_route():
    return jsonify(availability_manager.get_upcoming_interviews())

# ── Scheduler ──────────────────────────────────────────────────────────────────

@app.route('/api/scheduler/status', methods=['GET'])
def scheduler_status():
    return jsonify({'running': interview_scheduler.is_running(), 'due_now': availability_manager.get_due_interviews()})

@app.route('/api/scheduler/toggle', methods=['POST'])
def toggle_scheduler():
    if interview_scheduler.is_running():
        interview_scheduler.stop_scheduler()
        return jsonify({'running': False})
    interview_scheduler.start_scheduler()
    return jsonify({'running': True})

@app.route('/api/scheduler/trigger-now/<booking_id>', methods=['POST'])
def trigger_now(booking_id):
    booked = availability_manager.get_booked_slots()
    booking = next((b for b in booked if b['id'] == booking_id), None)
    if not booking:
        return jsonify({'error': 'Booking not found'}), 404
    cand = candidates_manager.get_candidate_by_id(booking['candidate_id'])
    phone = cand.get('candidate', {}).get('phone', '') if cand else ''
    call_result = call_service.trigger_interview_call(phone, booking['candidate_name'], booking['position'])
    conversation_id = call_result.get('conversation_id', '')
    raw = call_service.get_conversation_transcript(conversation_id)
    transcript_data = call_service.format_transcript(raw)
    recording_url = raw.get('recording_url', '')
    availability_manager.mark_call_triggered(booking_id)
    availability_manager.mark_call_completed(booking_id, conversation_id)
    if cand:
        candidates_manager.update_candidate(booking['candidate_id'], {
            'interview_completed': True, 'conversation_id': conversation_id,
            'conversation_text': transcript_data.get('conversation_text', ''),
            'conversation_summary': transcript_data.get('conversation_summary', ''),
            'recording_url': recording_url,
            'call_duration_seconds': transcript_data.get('duration_seconds', 0),
            'interview_status': 'completed'
        })
    return jsonify({'success': True, 'conversation_id': conversation_id, **transcript_data})

# ── LinkedIn ───────────────────────────────────────────────────────────────────

@app.route('/api/scraper/search', methods=['POST'])
def search_linkedin():
    data = request.json
    position, location, experience = data.get('position',''), data.get('location',''), data.get('experience','3')
    if not position or not location:
        return jsonify({'error': 'Position and location are required'}), 400
    if not config.APIFY_API_TOKEN:
        profiles = linkedin_scraper.get_mock_profiles(position, location)
        saved = [candidates_manager.save_scraped_profile(p, ai_evaluator.evaluate_linkedin_profile(p, position)) for p in profiles]
        return jsonify({'profiles': saved, 'count': len(saved), 'source': 'demo'})
    result, _ = linkedin_scraper.search_linkedin_people(position, location, experience)
    return jsonify(result)

@app.route('/api/scraper/profiles', methods=['GET'])
def get_scraped_profiles():
    return jsonify(candidates_manager.get_scraped_profiles())

@app.route('/api/scraper/save/<profile_id>', methods=['POST'])
def save_scraped_as_candidate(profile_id):
    profiles = candidates_manager.get_scraped_profiles()
    profile = next((p for p in profiles if p['id'] == profile_id), None)
    if not profile:
        return jsonify({'error': 'Profile not found'}), 404
    evaluation = profile.get('ai_evaluation') or ai_evaluator.evaluate_linkedin_profile(profile, profile.get('headline','General'))
    candidate = candidates_manager.save_candidate(evaluation, source='linkedin')
    google_sheets_service.save_candidate_to_sheet(candidate)
    return jsonify({'success': True, 'candidate': candidate})

# ── Settings ───────────────────────────────────────────────────────────────────

@app.route('/api/settings', methods=['GET'])
def get_settings():
    return jsonify({
        'gemini_api_key': '***' if config.GEMINI_API_KEY else '',
        'groq_api_key': '***' if config.GROQ_API_KEY else '',
        'apify_api_token': '***' if config.APIFY_API_TOKEN else '',
        'elevenlabs_api_key': '***' if config.ELEVENLABS_API_KEY else '',
        'google_sheets_id': config.GOOGLE_SHEETS_ID,
        'google_drive_folder_id': config.GOOGLE_DRIVE_FOLDER_ID,
        'company_email': config.COMPANY_EMAIL,
        'company_name': config.COMPANY_NAME,
        'recruiter_name': config.RECRUITER_NAME,
        'email_listener_active': email_listener.is_running(),
        'scheduler_active': interview_scheduler.is_running()
    })

@app.route('/api/settings', methods=['POST'])
def update_settings():
    data = request.json
    env_path = os.path.join(os.path.dirname(__file__), '.env')
    env_map = {
        'gemini_api_key':'GEMINI_API_KEY','groq_api_key':'GROQ_API_KEY',
        'apify_api_token':'APIFY_API_TOKEN','elevenlabs_api_key':'ELEVENLABS_API_KEY',
        'elevenlabs_agent_id':'ELEVENLABS_AGENT_ID','elevenlabs_phone_id':'ELEVENLABS_PHONE_NUMBER_ID',
        'google_sheets_id':'GOOGLE_SHEETS_ID','google_drive_folder_id':'GOOGLE_DRIVE_FOLDER_ID',
        'company_email':'COMPANY_EMAIL','company_name':'COMPANY_NAME','recruiter_name':'RECRUITER_NAME'
    }
    env_lines = {}
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if '=' in line and not line.startswith('#'):
                    k, v = line.split('=', 1)
                    env_lines[k] = v
    for field, env_key in env_map.items():
        if field in data and data[field] and data[field] != '***':
            env_lines[env_key] = data[field]
    with open(env_path, 'w') as f:
        for k, v in env_lines.items():
            f.write(f"{k}={v}\n")
    return jsonify({'success': True, 'message': 'Settings saved. Restart server to apply API key changes.'})

# ── OAuth2 Setup (Personal Gmail) ─────────────────────────────────────────

@app.route('/api/oauth2/setup', methods=['GET'])
def oauth2_setup():
    """Initiate OAuth2 authorization for personal Gmail account."""
    try:
        if not os.path.exists(config.OAUTH2_CREDENTIALS_FILE):
            return jsonify({
                'error': 'OAuth2 credentials file not found',
                'message': f'Place your OAuth2 credentials JSON at: {config.OAUTH2_CREDENTIALS_FILE}'
            }), 400
        
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow = InstalledAppFlow.from_client_secrets_file(
            config.OAUTH2_CREDENTIALS_FILE,
            scopes=['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.modify']
        )
        auth_url, state = flow.authorization_url(prompt='consent')
        
        # Store flow in session for callback
        import secrets
        state_token = secrets.token_urlsafe(32)
        flow_file = os.path.join(os.path.dirname(__file__), 'data', f'flow_{state_token}.json')
        os.makedirs(os.path.dirname(flow_file), exist_ok=True)
        
        # Save flow state
        with open(flow_file, 'w') as f:
            json.dump({'auth_url': auth_url, 'state': state}, f)
        
        return jsonify({
            'auth_url': auth_url,
            'state_token': state_token,
            'message': 'Visit the URL above to authorize access to your Gmail account'
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/oauth2/callback', methods=['GET'])
def oauth2_callback():
    """Handle OAuth2 authorization callback."""
    try:
        code = request.args.get('code')
        state_token = request.args.get('state')
        
        if not code:
            return jsonify({'error': 'No authorization code received'}), 400
        
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow = InstalledAppFlow.from_client_secrets_file(
            config.OAUTH2_CREDENTIALS_FILE,
            scopes=['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.modify']
        )
        
        creds = flow.run_local_server(port=0)
        
        # Save token
        os.makedirs(os.path.dirname(config.OAUTH2_TOKEN_FILE), exist_ok=True)
        with open(config.OAUTH2_TOKEN_FILE, 'w') as token:
            token.write(creds.to_json())
        
        # Enable OAuth2 in .env
        env_path = os.path.join(os.path.dirname(__file__), '.env')
        env_lines = {}
        if os.path.exists(env_path):
            with open(env_path) as f:
                for line in f:
                    line = line.strip()
                    if '=' in line and not line.startswith('#'):
                        k, v = line.split('=', 1)
                        env_lines[k] = v
        
        env_lines['USE_OAUTH2'] = 'true'
        with open(env_path, 'w') as f:
            for k, v in env_lines.items():
                f.write(f"{k}={v}\n")
        
        return jsonify({
            'success': True,
            'message': 'OAuth2 authorization successful! Please restart the server.'
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/oauth2/status', methods=['GET'])
def oauth2_status():
    """Check OAuth2 authorization status."""
    oauth2_active = os.path.exists(config.OAUTH2_TOKEN_FILE) and config.USE_OAUTH2
    return jsonify({
        'oauth2_active': oauth2_active,
        'token_exists': os.path.exists(config.OAUTH2_TOKEN_FILE),
        'use_oauth2_setting': config.USE_OAUTH2,
        'token_file': config.OAUTH2_TOKEN_FILE
    })

@app.route('/api/email-listener/toggle', methods=['POST'])
def toggle_email_listener():
    if email_listener.is_running():
        email_listener.stop_listener()
        return jsonify({'active': False})
    email_listener.start_listener(_on_new_cv_email)
    return jsonify({'active': True})

def _on_new_cv_email(cv_data):
    try:
        parsed = cv_parser.parse_cv(file_bytes=cv_data['pdf_bytes'])
        drive_url = google_drive_service.upload_cv(cv_data['pdf_bytes'], cv_data['filename'], parsed.get('email',''))
        open_jobs = job_manager.get_open_jobs()
        if not open_jobs: return
        evaluation = ai_evaluator.evaluate_candidate(parsed.get('raw_text',''), open_jobs)
        if not evaluation: return
        candidate = candidates_manager.save_candidate(evaluation, drive_url, cv_data.get('subject'))
        google_sheets_service.save_candidate_to_sheet(candidate)
        if evaluation.get('fit_score',{}).get('breakdown',{}).get('Status','') == 'appoint':
            cand_info = evaluation.get('candidate',{})
            name = f"{cand_info.get('first_name','')} {cand_info.get('last_name','')}".strip()
            booking = availability_manager.find_and_book_next_slot(
                candidate_id=candidate['id'], candidate_name=name,
                position=evaluation.get('selected_position',{}).get('position_name',''),
                candidate_email=cand_info.get('email','')
            )
            if booking:
                candidates_manager.update_candidate(candidate['id'], {
                    'interview_scheduled': True, 'interview_date': booking['date'],
                    'interview_time': booking['start_time'], 'booking_id': booking['id']
                })
    except Exception as e:
        logger.error(f"Email CV error: {e}")

# ── Startup ────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    os.makedirs('data', exist_ok=True)
    os.makedirs('credentials', exist_ok=True)
    interview_scheduler.start_scheduler()
    print("\n" + "─"*52)
    print("  🚀  Ligenix AI HR Platform")
    print("  →   http://localhost:5000")
    print("─"*52 + "\n")
    app.run(debug=config.DEBUG, host='0.0.0.0', port=5000, use_reloader=False)

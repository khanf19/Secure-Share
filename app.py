from flask import Flask, request, send_file, render_template, jsonify, redirect, url_for
from flask_socketio import SocketIO, emit
import secrets
import os
import time
import threading
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
import random
import string

app = Flask(__name__)
app.config['SECRET_KEY'] = 'securesharepro_secret'
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB
app.config['FILE_EXPIRY_HOURS'] = 24

socketio = SocketIO(app, cors_allowed_origins="*")

# Storage
files = {}  # {token: {'filename': str, 'timestamp': datetime, 'path': str}}
sessions = {}  # {token: {'sharer_id': str, 'viewers': []}}

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

def generate_token():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))

def cleanup_expired_files():
    current_time = datetime.now()
    for token in list(files.keys()):
        if current_time - files[token]['timestamp'] > timedelta(hours=app.config['FILE_EXPIRY_HOURS']):
            try:
                if os.path.exists(files[token]['path']):
                    os.remove(files[token]['path'])
                del files[token]
            except Exception as e:
                print(f"Error deleting file: {e}")

def periodic_cleanup():
    while True:
        time.sleep(3600)
        cleanup_expired_files()

threading.Thread(target=periodic_cleanup, daemon=True).start()

# Routes
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/screensharing')
def screensharing():
    return render_template('screensharing.html')

@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'No file selected'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    token = secrets.token_hex(3).upper()
    filename = secure_filename(file.filename)
    file_path = os.path.join(app.config['UPLOAD_FOLDER'], token)
    file.save(file_path)
    
    files[token] = {
        'filename': filename,
        'timestamp': datetime.now(),
        'path': file_path
    }
    
    return jsonify({
        'token': token,
        'filename': filename,
        'expires_in_hours': app.config['FILE_EXPIRY_HOURS']
    })

@app.route('/download/<token>')
def download_file(token):
    if token in files:
        file_info = files[token]
        if datetime.now() - file_info['timestamp'] > timedelta(hours=app.config['FILE_EXPIRY_HOURS']):
            try:
                if os.path.exists(file_info['path']):
                    os.remove(file_info['path'])
            except:
                pass
            del files[token]
            return "File has expired", 410
        
        if os.path.exists(file_info['path']):
            return send_file(file_info['path'], as_attachment=True, download_name=file_info['filename'])
    
    return "File not found", 404

@app.route('/access', methods=['POST'])
def access_file():
    token = request.form.get('token', '').upper()
    if token in files:
        return redirect(url_for('download_file', token=token))
    return jsonify({'error': 'Invalid token'}), 404

# SocketIO Events
@socketio.on('connect')
def handle_connect():
    print(f"Client connected: {request.sid}")

@socketio.on('disconnect')
def handle_disconnect():
    print(f"Client disconnected: {request.sid}")
    for token, session in list(sessions.items()):
        if session['sharer_id'] == request.sid:
            for viewer_id in session['viewers']:
                emit('message', {'type': 'peer-disconnected'}, room=viewer_id)
            del sessions[token]
        elif request.sid in session['viewers']:
            session['viewers'].remove(request.sid)

@socketio.on('start-sharing')
def handle_start_sharing():
    token = generate_token()
    sessions[token] = {'sharer_id': request.sid, 'viewers': []}
    emit('token-created', {'token': token})
    print(f"Screen sharing started - Token: {token}")

@socketio.on('stop-sharing')
def handle_stop_sharing():
    for token, session in list(sessions.items()):
        if session['sharer_id'] == request.sid:
            for viewer_id in session['viewers']:
                emit('message', {'type': 'peer-disconnected'}, room=viewer_id)
            del sessions[token]
            break

@socketio.on('join-session')
def handle_join_session(data):
    token = data.get('token', '').upper()
    if token not in sessions:
        emit('message', {'type': 'invalid-token'})
        return
    
    session = sessions[token]
    if request.sid not in session['viewers']:
        session['viewers'].append(request.sid)
    
    emit('viewer-joined', room=session['sharer_id'])
    print(f"Viewer joined session {token}")

@socketio.on('message')
def handle_message(data):
    # Find the session for this client
    client_session = None
    for token, session in sessions.items():
        if request.sid == session['sharer_id']:
            # Forward to all viewers
            for viewer_id in session['viewers']:
                emit('message', data, room=viewer_id)
            return
        elif request.sid in session['viewers']:
            # Forward to sharer
            emit('message', data, room=session['sharer_id'])
            return
    
    # Fallback: broadcast to all except sender
    emit('message', data, broadcast=True, include_self=False)

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=80, debug=True)
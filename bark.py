import os
import random
import json
import logging
from logging.handlers import RotatingFileHandler
import threading
import signal
import time
from datetime import datetime, timedelta
from flask import Flask, render_template_string, request, jsonify
from waitress import serve

SOUND_BASE_DIR = "/mnt/sounds"
RECENTLY_PLAYED_FILE = "/scripts/bark/recently_played.json"
PLAYBACK_COOLDOWN_DAYS = 30
FOLDER_SCAN_INTERVAL_SECONDS = 300
SUPPORTED_EXTENSIONS = ('.mp3', '.wav', '.ogg', '.flac', '.m4a')

# Logging configuration
LOG_DIR = "/scripts/bark/logs/"
LOG_FILE = os.path.join(LOG_DIR, "bark.log")
LOG_MAX_SIZE = 200 * 1024
LOG_BACKUP_COUNT = 3

# Web server settings
WEB_HOST = "0.0.0.0"
WEB_PORT = 80

# --- Set up logging ---
def setup_logger():
    os.makedirs(LOG_DIR, exist_ok=True)
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    
    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=LOG_MAX_SIZE,
        backupCount=LOG_BACKUP_COUNT,
        encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    return logger

logger = setup_logger()

# --- Initialize VLC ---
try:
    import vlc
    vlc_instance = vlc.Instance('--quiet', '--no-video')
    player = vlc_instance.media_player_new()
    logger.info("VLC initialized successfully")
    USE_VLC = True
except ImportError:
    logger.warning("VLC not available, will use basic playback")
    USE_VLC = False
    player = None
    vlc_instance = None

# --- Global State ---
class PlayerState:
    def __init__(self):
        self.current_volume = 22  # 0-100 scale
        self.currently_playing = None
        self.status = "Idle"
        self.known_folders = []
        self.recently_played = {}
        self.lock = threading.Lock()

state = PlayerState()

# Set initial volume
if USE_VLC and player:
    player.audio_set_volume(state.current_volume)

# --- Web App Setup ---
app = Flask(__name__)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Audio Player</title>
    <style>
        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            color: #e0e0e0;
            min-height: 100vh;
            padding: 15px;
        }
        
        .container {
            max-width: 900px;
            margin: 0 auto;
            background: rgba(30, 30, 46, 0.8);
            border-radius: 15px;
            padding: 25px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.4);
            backdrop-filter: blur(10px);
        }
        
        h1 {
            text-align: center;
            color: #00d9ff;
            margin-bottom: 10px;
            font-size: 2em;
            text-shadow: 0 0 10px rgba(0, 217, 255, 0.3);
        }
        
        .status-section {
            background: rgba(20, 20, 35, 0.6);
            border-radius: 10px;
            padding: 15px;
            margin-bottom: 20px;
            border: 1px solid rgba(0, 217, 255, 0.2);
        }
        
        .status {
            font-size: 1.1em;
            font-weight: 600;
            color: #00d9ff;
            margin-bottom: 8px;
        }
        
        .now-playing {
            color: #8b9dc3;
            font-style: italic;
            min-height: 1.2em;
            font-size: 0.95em;
        }
        
        .controls {
            display: flex;
            gap: 10px;
            align-items: center;
            margin-bottom: 20px;
            flex-wrap: wrap;
        }
        
        .volume-section {
            flex: 1;
            min-width: 200px;
            background: rgba(20, 20, 35, 0.4);
            padding: 15px;
            border-radius: 10px;
        }
        
        .volume-control {
            margin-top: 10px;
        }
        
        .volume-label {
            font-size: 0.9em;
            color: #8b9dc3;
            margin-bottom: 8px;
        }
        
        input[type="range"] {
            width: 100%;
            height: 6px;
            border-radius: 5px;
            background: rgba(139, 157, 195, 0.3);
            outline: none;
            -webkit-appearance: none;
        }
        
        input[type="range"]::-webkit-slider-thumb {
            -webkit-appearance: none;
            appearance: none;
            width: 18px;
            height: 18px;
            border-radius: 50%;
            background: #00d9ff;
            cursor: pointer;
            box-shadow: 0 0 10px rgba(0, 217, 255, 0.5);
        }
        
        input[type="range"]::-moz-range-thumb {
            width: 18px;
            height: 18px;
            border-radius: 50%;
            background: #00d9ff;
            cursor: pointer;
            border: none;
            box-shadow: 0 0 10px rgba(0, 217, 255, 0.5);
        }
        
        .btn {
            background: linear-gradient(135deg, #00d9ff 0%, #0099cc 100%);
            border: none;
            color: #fff;
            padding: 12px 20px;
            text-align: center;
            text-decoration: none;
            display: inline-block;
            font-size: 1em;
            font-weight: 600;
            cursor: pointer;
            border-radius: 8px;
            transition: all 0.3s ease;
            box-shadow: 0 4px 15px rgba(0, 217, 255, 0.3);
        }
        
        .btn:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(0, 217, 255, 0.5);
        }
        
        .btn:active {
            transform: translateY(0);
        }
        
        .btn-quick {
            background: linear-gradient(135deg, #ff6b6b 0%, #ee5a6f 100%);
            font-size: 1.2em;
            padding: 15px 30px;
            box-shadow: 0 4px 15px rgba(255, 107, 107, 0.3);
        }
        
        .btn-quick:hover {
            box-shadow: 0 6px 20px rgba(255, 107, 107, 0.5);
        }
        
        .btn-stop {
            background: linear-gradient(135deg, #ff4757 0%, #d63031 100%);
            box-shadow: 0 4px 15px rgba(255, 71, 87, 0.3);
        }
        
        .btn-stop:hover {
            box-shadow: 0 6px 20px rgba(255, 71, 87, 0.5);
        }
        
        .btn-small {
            padding: 8px 15px;
            font-size: 0.9em;
        }
        
        .action-buttons {
            display: flex;
            gap: 10px;
            margin-bottom: 20px;
            flex-wrap: wrap;
        }
        
        .action-buttons > * {
            flex: 1;
            min-width: 150px;
        }
        
        h2 {
            color: #00d9ff;
            margin-top: 25px;
            margin-bottom: 15px;
            font-size: 1.4em;
        }
        
        .folders {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
            gap: 12px;
            margin-top: 15px;
        }
        
        .folder {
            background: rgba(20, 20, 35, 0.6);
            padding: 20px 15px;
            border-radius: 10px;
            cursor: pointer;
            text-align: center;
            transition: all 0.3s ease;
            border: 2px solid rgba(0, 217, 255, 0.2);
            font-weight: 500;
        }
        
        .folder:hover {
            background: rgba(0, 217, 255, 0.15);
            border-color: #00d9ff;
            transform: translateY(-3px);
            box-shadow: 0 5px 15px rgba(0, 217, 255, 0.3);
        }
        
        .folder:active {
            transform: translateY(-1px);
        }
        
        .playing {
            animation: pulse 2s infinite;
            border-color: #ff6b6b !important;
        }
        
        @keyframes pulse {
            0%, 100% { box-shadow: 0 0 10px rgba(255, 107, 107, 0.5); }
            50% { box-shadow: 0 0 20px rgba(255, 107, 107, 0.8); }
        }
        
        @media (max-width: 600px) {
            .container {
                padding: 15px;
            }
            
            h1 {
                font-size: 1.5em;
            }
            
            .folders {
                grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
                gap: 10px;
            }
            
            .controls {
                flex-direction: column;
            }
            
            .volume-section {
                width: 100%;
            }
            
            .action-buttons {
                flex-direction: column;
            }
            
            .action-buttons > * {
                width: 100%;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>🎵 RPi Audio Player</h1>
        
        <div class="status-section">
            <div id="status" class="status">Status: Idle</div>
            <div id="now-playing" class="now-playing"></div>
        </div>
        
        <div class="action-buttons">
            <button id="quick-play" class="btn btn-quick">⚡ Quick Play</button>
            <button id="stop" class="btn btn-stop">⏹ Stop</button>
        </div>
        
        <div class="controls">
            <button id="vol-down" class="btn btn-small">🔉 -5</button>
            <div class="volume-section">
                <div class="volume-label" id="volume-display">Volume: 22%</div>
                <div class="volume-control">
                    <input type="range" id="volume" min="0" max="100" value="22">
                </div>
            </div>
            <button id="vol-up" class="btn btn-small">🔊 +5</button>
        </div>
        
        <h2>📁 Sound Folders</h2>
        <button id="refresh-folders" class="btn btn-small">🔄 Refresh</button>
        <div id="folders" class="folders">
            <div class="folder">Loading...</div>
        </div>
    </div>

    <script>
        let volume = 22;
        let currentlyPlayingFolder = null;
        
        const statusEl = document.getElementById('status');
        const nowPlayingEl = document.getElementById('now-playing');
        const volumeEl = document.getElementById('volume');
        const volumeDisplayEl = document.getElementById('volume-display');
        const foldersContainerEl = document.getElementById('folders');
        const volUpBtn = document.getElementById('vol-up');
        const volDownBtn = document.getElementById('vol-down');
        const stopBtn = document.getElementById('stop');
        const quickPlayBtn = document.getElementById('quick-play');
        const refreshFoldersBtn = document.getElementById('refresh-folders');
        
        function initUI() {
            fetchStatus();
            fetchFolders();
            
            volumeEl.addEventListener('input', function() {
                volume = parseInt(this.value);
                volumeDisplayEl.textContent = `Volume: ${volume}%`;
            });
            
            volumeEl.addEventListener('change', function() {
                setVolume(volume);
            });
            
            volUpBtn.addEventListener('click', function() {
                volume = Math.min(100, volume + 5);
                volumeEl.value = volume;
                volumeDisplayEl.textContent = `Volume: ${volume}%`;
                setVolume(volume);
            });
            
            volDownBtn.addEventListener('click', function() {
                volume = Math.max(0, volume - 5);
                volumeEl.value = volume;
                volumeDisplayEl.textContent = `Volume: ${volume}%`;
                setVolume(volume);
            });
            
            stopBtn.addEventListener('click', stopPlayback);
            quickPlayBtn.addEventListener('click', quickPlay);
            refreshFoldersBtn.addEventListener('click', fetchFolders);
            
            setInterval(fetchStatus, 2000);
            setInterval(fetchFolders, 300000);
        }
        
        function fetchStatus() {
            fetch('/api/status')
                .then(response => response.json())
                .then(data => {
                    statusEl.textContent = `Status: ${data.status}`;
                    
                    if (data.playing) {
                        const parts = data.playing.split('/');
                        const folder = parts[parts.length - 2] || 'Unknown';
                        const filename = parts[parts.length - 1];
                        nowPlayingEl.textContent = `♪ ${filename}`;
                        updatePlayingFolder(folder);
                    } else {
                        nowPlayingEl.textContent = '';
                        updatePlayingFolder(null);
                    }
                    
                    if (volume !== data.volume) {
                        volume = data.volume;
                        volumeEl.value = volume;
                        volumeDisplayEl.textContent = `Volume: ${volume}%`;
                    }
                })
                .catch(error => console.error('Error fetching status:', error));
        }
        
        function fetchFolders() {
            fetch('/api/folders')
                .then(response => response.json())
                .then(folders => {
                    foldersContainerEl.innerHTML = '';
                    if (folders.length === 0) {
                        foldersContainerEl.innerHTML = '<div class="folder">No folders found</div>';
                        return;
                    }
                    folders.forEach(folder => {
                        const folderEl = document.createElement('div');
                        folderEl.className = 'folder';
                        folderEl.textContent = folder;
                        folderEl.dataset.folder = folder;
                        folderEl.addEventListener('click', () => playFolder(folder));
                        foldersContainerEl.appendChild(folderEl);
                    });
                    if (currentlyPlayingFolder) {
                        updatePlayingFolder(currentlyPlayingFolder);
                    }
                })
                .catch(error => console.error('Error fetching folders:', error));
        }
        
        function updatePlayingFolder(folderName) {
            currentlyPlayingFolder = folderName;
            document.querySelectorAll('.folder').forEach(el => {
                if (el.dataset.folder === folderName) {
                    el.classList.add('playing');
                } else {
                    el.classList.remove('playing');
                }
            });
        }
        
        function playFolder(folderName) {
            fetch(`/api/play/${encodeURIComponent(folderName)}`, {
                method: 'POST'
            })
                .then(response => response.json())
                .then(data => {
                    console.log(`Playing from folder: ${folderName}`);
                    setTimeout(fetchStatus, 500);
                })
                .catch(error => console.error(`Error playing folder ${folderName}:`, error));
        }
        
        function quickPlay() {
            fetch('/api/quick-play', {
                method: 'POST'
            })
                .then(response => response.json())
                .then(data => {
                    console.log('Quick play started');
                    setTimeout(fetchStatus, 500);
                })
                .catch(error => console.error('Error with quick play:', error));
        }
        
        function stopPlayback() {
            fetch('/api/stop', {
                method: 'POST'
            })
                .then(response => response.json())
                .then(data => {
                    console.log('Playback stopped');
                    setTimeout(fetchStatus, 500);
                })
                .catch(error => console.error('Error stopping playback:', error));
        }
        
        function setVolume(level) {
            fetch('/api/volume', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ volume: level })
            })
                .then(response => response.json())
                .then(data => {
                    console.log(`Volume set to: ${data.volume}%`);
                })
                .catch(error => console.error('Error setting volume:', error));
        }
        
        document.addEventListener('DOMContentLoaded', initUI);
    </script>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/folders', methods=['GET'])
def get_folders():
    scan_folders()
    return jsonify(state.known_folders)

@app.route('/api/play/<path:folder_name>', methods=['POST'])
def play_folder(folder_name):
    clean_folder = folder_name.strip('{}')
    play_random_from_folder(clean_folder)
    return jsonify({"status": "playing", "folder": clean_folder})

@app.route('/api/quick-play', methods=['POST'])
def quick_play():
    if not state.known_folders:
        scan_folders()
    
    if not state.known_folders:
        return jsonify({"status": "error", "message": "No folders available"}), 404
    
    random_folder = random.choice(state.known_folders)
    play_random_from_folder(random_folder)
    return jsonify({"status": "playing", "folder": random_folder})

@app.route('/api/stop', methods=['POST'])
def stop_playback():
    stop_player()
    return jsonify({"status": "stopped"})

@app.route('/api/volume', methods=['POST'])
def set_volume():
    try:
        volume = int(request.json.get('volume', state.current_volume))
        if 0 <= volume <= 100:
            state.current_volume = volume
            if USE_VLC and player:
                player.audio_set_volume(volume)
            logger.info(f"Volume set to {volume}%")
            return jsonify({"status": "success", "volume": volume})
        return jsonify({"status": "error", "message": "Volume must be between 0 and 100"}), 400
    except Exception as e:
        logger.error(f"Error setting volume: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/status', methods=['GET'])
def get_status():
    # Check if music is still playing
    with state.lock:
        if state.currently_playing and USE_VLC and player:
            if not player.is_playing():
                # Music finished
                state.status = "Idle"
                state.currently_playing = None
    
    return jsonify({
        "status": state.status,
        "volume": state.current_volume,
        "playing": state.currently_playing
    })

# --- Recently Played Logic ---
def load_recently_played():
    try:
        with open(RECENTLY_PLAYED_FILE, 'r') as f:
            data = json.load(f)
        cutoff_time = datetime.now() - timedelta(days=PLAYBACK_COOLDOWN_DAYS)
        state.recently_played = {
            filepath: ts_str
            for filepath, ts_str in data.items()
            if datetime.fromisoformat(ts_str) > cutoff_time
        }
        logger.info(f"Loaded {len(state.recently_played)} recent files.")
    except FileNotFoundError:
        logger.info("Recently played file not found, starting fresh.")
        state.recently_played = {}
    except (json.JSONDecodeError, TypeError) as e:
        logger.error(f"Error loading recently played file: {e}. Starting fresh.")
        state.recently_played = {}

def save_recently_played():
    try:
        os.makedirs(os.path.dirname(RECENTLY_PLAYED_FILE), exist_ok=True)
        with open(RECENTLY_PLAYED_FILE, 'w') as f:
            json.dump(state.recently_played, f, indent=2)
    except IOError as e:
        logger.error(f"Error saving recently played file: {e}")

def mark_as_played(relative_filepath):
    state.recently_played[relative_filepath] = datetime.now().isoformat()
    save_recently_played()

def is_recently_played(relative_filepath):
    if relative_filepath not in state.recently_played:
        return False
    cutoff_time = datetime.now() - timedelta(days=PLAYBACK_COOLDOWN_DAYS)
    return datetime.fromisoformat(state.recently_played[relative_filepath]) > cutoff_time

# --- Audio Playback with VLC ---
def play_audio_file(filepath):
    with state.lock:
        try:
            if not USE_VLC or not player:
                logger.error("VLC player not available")
                state.status = "Error: VLC not available"
                return
            
            logger.info(f"Loading and playing: {filepath}")
            state.status = f"Playing: {os.path.basename(filepath)}"
            state.currently_playing = filepath
            
            # Stop any currently playing media
            player.stop()
            
            # Load and play the file
            media = vlc_instance.media_new(filepath)
            player.set_media(media)
            player.audio_set_volume(state.current_volume)
            player.play()
            
            # Give VLC a moment to start
            time.sleep(0.1)
            
            logger.info(f"Successfully started playback: {filepath}")
            
        except Exception as e:
            logger.error(f"Error playing audio file: {e}")
            state.status = "Error during playback"
            state.currently_playing = None

def stop_player():
    with state.lock:
        try:
            if USE_VLC and player:
                player.stop()
            state.status = "Idle"
            state.currently_playing = None
            logger.info("Playback stopped")
        except Exception as e:
            logger.error(f"Error stopping playback: {e}")

def play_random_from_folder(folder_name):
    if folder_name.lower() == "stop":
        stop_player()
        return
            
    folder_path = os.path.join(SOUND_BASE_DIR, folder_name)

    if not os.path.isdir(folder_path):
        logger.error(f"Folder not found: {folder_path}")
        with state.lock:
            state.status = f"Error: Folder not found: {folder_name}"
        return

    try:
        all_files = [
            f for f in os.listdir(folder_path)
            if os.path.isfile(os.path.join(folder_path, f)) and f.lower().endswith(SUPPORTED_EXTENSIONS)
        ]
    except OSError as e:
        logger.error(f"Error listing files in {folder_path}: {e}")
        with state.lock:
            state.status = f"Error reading folder: {folder_name}"
        return

    if not all_files:
        logger.warning(f"No supported audio files found in: {folder_path}")
        with state.lock:
            state.status = f"No audio files in: {folder_name}"
        return

    all_relative_paths = [os.path.join(folder_name, f) for f in all_files]

    # Filter out recently played files
    eligible_files = [
        rel_path for rel_path in all_relative_paths
        if not is_recently_played(rel_path)
    ]

    chosen_relative_path = None
    if eligible_files:
        chosen_relative_path = random.choice(eligible_files)
        logger.info(f"Chose from eligible files: {chosen_relative_path}")
    elif all_relative_paths:
        chosen_relative_path = random.choice(all_relative_paths)
        logger.info(f"All files recently played, chose random: {chosen_relative_path}")
    else:
        logger.warning(f"Could not select a file from {folder_name}")
        with state.lock:
            state.status = f"Error selecting file from: {folder_name}"
        return

    if chosen_relative_path:
        full_path = os.path.join(SOUND_BASE_DIR, chosen_relative_path)
        mark_as_played(chosen_relative_path)
        play_audio_file(full_path)

# --- Folder Scanning ---
def get_sound_folders():
    try:
        entries = os.listdir(SOUND_BASE_DIR)
        folders = [
            entry for entry in entries
            if os.path.isdir(os.path.join(SOUND_BASE_DIR, entry))
        ]
        folders = [f for f in folders if os.path.isdir(os.path.realpath(os.path.join(SOUND_BASE_DIR, f)))]
        folders.sort()
        return folders
    except FileNotFoundError:
        logger.error(f"Sound base directory not found: {SOUND_BASE_DIR}")
        return []
    except OSError as e:
        logger.error(f"Error scanning sound directory {SOUND_BASE_DIR}: {e}")
        return []

def scan_folders():
    current_folders = get_sound_folders()
    if current_folders != state.known_folders:
        logger.info(f"Folder list changed. Found: {current_folders}")
        state.known_folders = current_folders
        return True
    return False

# --- Main Function ---
def main():
    def signal_handler(sig, frame):
        logger.info("Received shutdown signal, exiting...")
        stop_player()
        os._exit(0)
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    logger.info("=" * 50)
    logger.info("RPi Audio Player starting up (VLC version)...")
    logger.info(f"Sound directory: {SOUND_BASE_DIR}")
    logger.info(f"VLC available: {USE_VLC}")
    logger.info("=" * 50)
    
    if not USE_VLC:
        logger.error("VLC is required! Please install: sudo apt-get install vlc python3-vlc")
    
    load_recently_played()
    scan_folders()
    
    def folder_scanner():
        while True:
            time.sleep(FOLDER_SCAN_INTERVAL_SECONDS)
            scan_folders()
    
    scanner_thread = threading.Thread(target=folder_scanner, daemon=True)
    scanner_thread.start()
    
    logger.info(f"Starting web server on {WEB_HOST}:{WEB_PORT}")
    try:
        serve(app, host=WEB_HOST, port=WEB_PORT, threads=2)
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        stop_player()
        logger.info("Shutdown complete.")

if __name__ == "__main__":
    main()

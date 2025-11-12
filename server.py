import os
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from flask import Flask, send_file, jsonify
from threading import Lock

from scraper import *
from utils import *

# ========== CONFIG ==========
CFR_URL = os.getenv('CFR_URL', 'https://www.cfrcalatori.ro/ro/_info-tren?')
# If you discover a JSON endpoint from the site's network calls, set it here for much faster and reliable parsing
CFR_JSON_ENDPOINT = os.getenv('CFR_JSON_ENDPOINT', '')  # e.g. 'https://.../trains.json'

OUTPUT_DIR = Path(os.getenv('OUTPUT_DIR', './cfr_output'))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DAILY_FILENAME = 'cfr_delays_{date}.txt'  # {date} => YYYY-MM-DD
LATEST_SYMLINK = OUTPUT_DIR / 'latest.txt'

# Backup/secure save settings
ENABLE_ENCRYPTED_BACKUP = os.getenv('ENABLE_ENCRYPTED_BACKUP', '1') == '1'
BACKUP_EVERY_RUNS = int(os.getenv('BACKUP_EVERY_RUNS', '96'))  # e.g. every 96 runs ~ once per day if run every 15 min
BACKUP_DIR = OUTPUT_DIR / 'backups'
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
# If no key provided, script will generate one and save it locally (keep safe)
FERNET_KEY_FILE = OUTPUT_DIR / 'fernet.key'

# Scheduler settings
# We'll schedule at 0,15,30,45
CRON_MINUTES = '0,15,30,45'

# HTTP server settings
HTTP_HOST = os.getenv('HTTP_HOST', '0.0.0.0')
HTTP_PORT = int(os.getenv('HTTP_PORT', '8080'))

# Requests
REQUEST_TIMEOUT = 15  # sec
MAX_RETRIES = 3
RETRY_BACKOFF = 2  # exponential

# Logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger('cfr-monitor')

# ========== UTILITIES ==========
_run_lock = Lock()
_run_counter = 0


def run_once() -> Optional[Path]:
    global _run_counter
    with _run_lock:
        _run_counter += 1
        logger.info('Run #%d starting', _run_counter)
        resp = None

        # Prefer JSON endpoint if configured
        if CFR_JSON_ENDPOINT:
            resp = fetch_with_retries(CFR_JSON_ENDPOINT)
            if resp:
                parsed = try_parse_json_endpoint(resp)
                if parsed is None:
                    logger.warning('JSON endpoint returned data but could not be interpreted as train list')
                else:
                    rows = parsed
            else:
                rows = None
        else:
            resp = fetch_with_retries(CFR_URL)
            rows = None
            if resp:
                # try json first (some sites return JSON with application/json)
                parsed_json = try_parse_json_endpoint(resp)
                if parsed_json:
                    rows = parsed_json
                else:
                    rows = try_parse_html(resp)

        if resp is None or rows is None:
            logger.error('No data obtained; skipping saving for this run')
            return None

        # Normalize rows
        out_lines = []
        for entry in rows:
            try:
                line = normalize_entry_to_output_format(entry)
                if line:
                    out_lines.append(line)
            except Exception as e:
                logger.exception('Failed to normalize entry: %s', e)

        if not out_lines:
            logger.warning('No valid lines after normalization')
            return None

        date_str = datetime.utcnow().strftime('%Y-%m-%d')
        out_path = OUTPUT_DIR / DAILY_FILENAME.format(date=date_str)
        header = f'# Generated UTC {datetime.utcnow().isoformat()}\n'
        body = '\n'.join(out_lines) + '\n'

        # Append below header — if file does not exist, create with header
        if not out_path.exists():
            out_path.write_text(header + body, encoding='utf-8')
        else:
            # append a timestamped block
            with out_path.open('a', encoding='utf-8') as f:
                f.write('\n' + '# Update UTC ' + datetime.utcnow().isoformat() + '\n')
                f.write(body)

        # update latest symlink
        try:
            if LATEST_SYMLINK.exists() or LATEST_SYMLINK.is_symlink():
                LATEST_SYMLINK.unlink()
            LATEST_SYMLINK.symlink_to(out_path.name)
        except Exception as e:
            logger.warning('Could not update symlink: %s', e)

        # occasional encrypted backup
        if ENABLE_ENCRYPTED_BACKUP and (_run_counter % BACKUP_EVERY_RUNS == 0):
            key = load_or_create_fernet_key(FERNET_KEY_FILE)
            save_encrypted_backup((header + body).encode('utf-8'), key)

        logger.info('Saved output to %s', out_path)
        return out_path


app = Flask(__name__)


@app.route('/latest')
def latest():
    if not LATEST_SYMLINK.exists():
        return jsonify({'error': 'no data yet'}), 404
    target = OUTPUT_DIR / LATEST_SYMLINK.read_text().strip() if LATEST_SYMLINK.is_file() else OUTPUT_DIR / LATEST_SYMLINK.name
    if not target.exists():
        # try to resolve symlink
        try:
            target = (OUTPUT_DIR / os.readlink(LATEST_SYMLINK)).resolve()
        except Exception:
            return jsonify({'error': 'latest target missing'}), 404
    return send_file(target, as_attachment=True)


@app.route('/health')
def health():
    return jsonify({'status': 'ok', 'last_run': _run_counter})


def start_scheduler():
    scheduler = BackgroundScheduler()
    # Run immediately at start and then on cron (0,15,30,45)
    scheduler.add_job(run_once, 'date', run_date=datetime.utcnow() + timedelta(seconds=1))
    trigger = CronTrigger(minute=CRON_MINUTES)
    scheduler.add_job(run_once, trigger)
    scheduler.start()
    logger.info('Scheduler started (runs at minutes %s each hour)', CRON_MINUTES)
    return scheduler


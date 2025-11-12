"""
CFR Delay Monitor
=================
Script Python pentru monitorizarea întârzierilor trenurilor de pe site-ul CFR.

Funcționalități:
- Preia HTML-ul paginii/endpoint-ului CFR (configurabil).
- Încearcă să parseeze datele (JSON/HTML) și să le salveze într-un fișier în formatul cerut:
    <nr_tren>: <plecare>--<sosire>--<ora_int_15_min>;<intarziere>;<locatie_actuala>;<unde_trebuia_sa_fie>--...--<ora_int_15_min>;<intarziere>;<locatie_actuala>;<unde_trebuia_sa_fie>
- Rulează programul periodic la minutele 00, 15, 30, 45 (folosind APScheduler).
- Rotire fișiere (daily) și backup criptat ocazional.
- Server web simplu (Flask) care servește ultimul fisier și un endpoint health.

Instrucțiuni rapide:
1) Configurează variabilele din secțiunea CONFIG (URL, calea fișierelor și opțiunile de criptare).
2) Instalează dependențe:
    pip install requests beautifulsoup4 apscheduler flask cryptography
3) Rulează:
    python cfr_delay_monitor.py

Notă: Parsarea este robustă dar depinde de structura reală a site-ului CFR. Dacă site-ul are API JSON, setează CFR_JSON_ENDPOINT. Dacă pagina folosește JS pentru a popula tabelele, este recomandat să identifici endpoint-ul JSON folosit de site (devtools Network) și să îl setezi.

"""

import os
import sys
import time
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional

import requests
from bs4 import BeautifulSoup
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from flask import Flask, send_file, jsonify
from cryptography.fernet import Fernet
from threading import Lock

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


def load_or_create_fernet_key(path: Path) -> bytes:
    if path.exists():
        key = path.read_bytes()
        logger.info('Loaded existing Fernet key from %s', path)
        return key
    key = Fernet.generate_key()
    path.write_bytes(key)
    logger.warning('Generated new Fernet key and saved to %s — keep this file secret!', path)
    return key


def save_encrypted_backup(data: bytes, key: bytes, suffix: str = '') -> Path:
    f = Fernet(key)
    token = f.encrypt(data)
    tstamp = datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')
    out = BACKUP_DIR / f'cfr_backup_{tstamp}{suffix}.enc'
    out.write_bytes(token)
    logger.info('Encrypted backup saved: %s', out)
    return out


# ========== FETCH ==========

def fetch_with_retries(url: str, timeout: int = REQUEST_TIMEOUT) -> Optional[requests.Response]:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            r = requests.get(url, timeout=timeout, headers={'User-Agent': 'cfr-monitor/1.0'})
            r.raise_for_status()
            return r
        except Exception as e:
            wait = RETRY_BACKOFF ** (attempt - 1)
            logger.warning('Fetch failed (attempt %d/%d) %s — retrying in %ds', attempt, MAX_RETRIES, e, wait)
            time.sleep(wait)
    logger.error('Failed to fetch %s after %d attempts', url, MAX_RETRIES)
    return None


# ========== PARSING ==========

def try_parse_json_endpoint(resp: requests.Response) -> Optional[List[Dict]]:
    try:
        data = resp.json()
        # The exact structure depends on the endpoint; try to locate a trains list
        # Heuristic: look for a list under 'trains' or top-level list
        if isinstance(data, dict):
            if 'trains' in data and isinstance(data['trains'], list):
                return data['trains']
            # fallback: search for first list value
            for v in data.values():
                if isinstance(v, list):
                    return v
        elif isinstance(data, list):
            return data
    except Exception:
        return None
    return None


def try_parse_html(resp: requests.Response) -> Optional[List[Dict]]:
    html = resp.text
    soup = BeautifulSoup(html, 'html.parser')

    # Heuristic parsing: try to find a table of trains
    tables = soup.find_all('table')
    for table in tables:
        # convert rows to dicts
        headers = [th.get_text(strip=True).lower() for th in table.find_all('th')]
        if not headers:
            continue
        rows = []
        for tr in table.find_all('tr'):
            cells = tr.find_all(['td', 'th'])
            if len(cells) != len(headers):
                continue
            row = {headers[i]: cells[i].get_text(strip=True) for i in range(len(headers))}
            rows.append(row)
        if rows:
            logger.info('Parsed %d rows from an HTML table', len(rows))
            return rows

    # Another heuristic: find repeated .train or .row elements
    candidates = []
    for div in soup.find_all(True, class_=lambda x: x and ('train' in x or 'row' in x or 'linie' in x)):
        text = div.get_text('||', strip=True)
        if text:
            candidates.append({'raw': text})
    if candidates:
        logger.info('Parsed %d candidate train entries by class heuristics', len(candidates))
        return candidates

    logger.warning('No obvious train data found using heuristics')
    return None


# ========== NORMALIZE & FORMAT ==========

def normalize_entry_to_output_format(entry: Dict) -> Optional[str]:
    """Take a generic entry (dict) and try to produce a single-line string in the requested format.

    Format per-train:
    <nr_tren>: <plecare>--<sosire>--<ora_int_15_min>;<intarziere>;<locatie_actuala>;<unde_trebuia_sa_fie>--... (multiple checkpoints separated by --)
    """
    # We attempt to find keys commonly present
    # This is best-effort: if essential fields are missing, return None
    nr = None
    if 'nr_tren' in entry:
        nr = entry.get('nr_tren')
    for k in ('tren', 'nr', 'numar'):
        if not nr and k in entry:
            nr = entry.get(k)
    if not nr:
        # try scanning values that look like numbers
        for v in entry.values():
            if isinstance(v, str) and v.isdigit() and len(v) <= 6:
                nr = v
                break
    if not nr:
        # cannot determine train number reliably; skip
        return None

    plecare = entry.get('plecare') or entry.get('from') or entry.get('origin') or entry.get('statie_plecare') or ''
    sosire = entry.get('sosire') or entry.get('to') or entry.get('destination') or entry.get('statie_sosire') or ''

    # We need checkpoints: try to form list of (ora_int_15_min, intarziere, locatie_actuala, unde_trebuia_sa_fie)
    checkpoints = []
    # If entry contains a 'route' or 'checkpoints' field that's a list
    if 'checkpoints' in entry and isinstance(entry['checkpoints'], list):
        for cp in entry['checkpoints']:
            t = cp.get('time') or cp.get('ora') or ''
            o = cp.get('delay') or cp.get('intarziere') or ''
            loc = cp.get('location') or cp.get('locatie') or ''
            should = cp.get('scheduled') or cp.get('programat') or ''
            checkpoints.append((t, o, loc, should))
    else:
        # Attempt to extract a few fields from flat structure
        t = entry.get('ora') or entry.get('time') or entry.get('ora_int') or ''
        o = entry.get('intarziere') or entry.get('delay') or entry.get('int') or ''
        loc = entry.get('locatie') or entry.get('location') or entry.get('statie') or ''
        should = entry.get('programat') or entry.get('scheduled') or ''
        if any((t, o, loc, should)):
            checkpoints.append((t, o, loc, should))

    if not checkpoints:
        # Fallback: create 1 raw checkpoint
        raw = entry.get('raw') or ' '.join(str(v) for v in entry.values())
        checkpoints.append((datetime.utcnow().strftime('%H:%M'), '', raw[:50], ''))

    # Normalize times into 15-min bucket: find nearest quarter
    formatted_checkpoints = []
    for t, o, loc, should in checkpoints:
        try:
            if t:
                parsed = datetime.strptime(t.strip(), '%H:%M')
            else:
                parsed = datetime.utcnow()
            minute = (parsed.minute // 15) * 15
            rounded = parsed.replace(minute=minute, second=0, microsecond=0)
            time_str = rounded.strftime('%H:%M')
        except Exception:
            time_str = t or datetime.utcnow().strftime('%H:%M')
        o_str = str(o).replace(';', ',')
        loc_str = str(loc).replace(';', ',')
        should_str = str(should).replace(';', ',')
        formatted_checkpoints.append(f"{time_str};{o_str};{loc_str};{should_str}")

    line = f"{nr}: {plecare}--{sosire}--" + "--".join(formatted_checkpoints)
    return line


# ========== MAIN WORKFLOW ==========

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


# ========== SCHEDULER & SERVER ==========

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


def main():
    scheduler = start_scheduler()
    try:
        logger.info('Starting Flask server on %s:%d', HTTP_HOST, HTTP_PORT)
        # Run Flask in non-blocking mode is fine because scheduler is background
        app.run(host=HTTP_HOST, port=HTTP_PORT)
    except (KeyboardInterrupt, SystemExit):
        logger.info('Shutting down...')
        scheduler.shutdown()


if __name__ == '__main__':
    main()

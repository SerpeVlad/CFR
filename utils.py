import os
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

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





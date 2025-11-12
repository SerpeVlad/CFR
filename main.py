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
import logging
from pathlib import Path
from server import app, start_scheduler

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
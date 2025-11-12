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






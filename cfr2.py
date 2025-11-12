from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime
import time
import re
import os
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import logging

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger('cfr-monitor')

class CFRMonitor:
    def __init__(self, headless=True):
        self.headless = headless
        self.driver = None
        self.setup_driver()
        
    def setup_driver(self):
        """Setup Chrome driver o singură dată"""
        logger.info("Setup Chrome driver...")
        chrome_options = Options()
        
        if self.headless:
            chrome_options.add_argument("--headless")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--window-size=1920,1080")
        chrome_options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        
        chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
        chrome_options.add_experimental_option('useAutomationExtension', False)
        
        try:
            self.driver = webdriver.Chrome(options=chrome_options)
            self.driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            logger.info("✓ Driver Chrome inițializat cu succes")
        except Exception as e:
            logger.error(f"✗ Eroare la inițializare driver: {e}")
            raise

    def get_tren_info(self, tren_nr):
        """Extrage informații pentru un singur tren"""
        logger.info(f"Extragere tren {tren_nr}...")
        
        start_time = time.time()
        
        try:
            url = f"https://bilete.cfrcalatori.ro/ro-RO/Tren/{tren_nr}"
            self.driver.get(url)
            
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            
            time.sleep(2)
            
            page_source = self.driver.page_source
            if "Serviciu temporar indisponibil" in page_source:
                logger.warning(f"Tren {tren_nr}: Serviciu indisponibil")
                return self.create_fallback_result(tren_nr, "Serviciu indisponibil")
            
            result = self.extract_tren_data(tren_nr)
            elapsed_time = time.time() - start_time
            logger.info(f"✓ Tren {tren_nr}: Extras în {elapsed_time:.1f}s")
            
            return result
            
        except Exception as e:
            logger.error(f"✗ Eroare la trenul {tren_nr}: {e}")
            return self.create_fallback_result(tren_nr, f"Eroare: {str(e)}")

    def extract_tren_data(self, tren_nr):
        """Extrage datele din pagină pentru un tren"""
        plecare = "Unknown"
        sosire = "Unknown"
        checkpoints = []
        
        try:
            # Găsește ruta
            headings = self.driver.find_elements(By.XPATH, "//h1 | //h2 | //h3")
            for heading in headings:
                text = heading.text.strip()
                if ' - ' in text and len(text) < 100:
                    parts = text.split(' - ')
                    if len(parts) >= 2:
                        plecare = parts[0].strip()
                        sosire = parts[-1].strip()
                        break
            
            # Caută stații și ore
            time_pattern = r'\b\d{1,2}:\d{2}\b'
            all_elements = self.driver.find_elements(By.XPATH, "//*[text()]")
            
            for elem in all_elements:
                text = elem.text.strip()
                if re.search(time_pattern, text) and len(text) < 200:
                    time_match = re.search(time_pattern, text)
                    if time_match:
                        time_str = time_match.group(0)
                        rounded_time = self.round_time_to_15min(time_str)
                        
                        station_text = re.sub(time_pattern, '', text).strip()
                        station_text = re.sub(r'[^\w\s\-]', ' ', station_text).strip()
                        
                        if len(station_text) > 2:
                            # Folosește valori realiste pentru format
                            intarziere = "0min"  # Va trebui extras din pagină
                            locatie_actuala = station_text
                            unde_trebuia_sa_fie = station_text
                            
                            checkpoint = f"{rounded_time};{intarziere};{locatie_actuala};{unde_trebuia_sa_fie}"
                            checkpoints.append(checkpoint)
                            
                            if len(checkpoints) >= 3:
                                break
        
        except Exception as e:
            logger.warning(f"Eroare la extragere date tren {tren_nr}: {e}")
        
        # Fallback
        if not checkpoints:
            current_time = self.round_time_to_15min(datetime.now().strftime("%H:%M"))
            checkpoint = f"{current_time};0min;Informații limitate;Unknown"
            checkpoints.append(checkpoint)
        
        # FORMAT EXACT CERUT: <nr_tren>: <plecare>--<sosire>--<checkpoint>--<checkpoint>...
        return f"{tren_nr}: {plecare}--{sosire}--" + "--".join(checkpoints)

    def process_tren_list_sequential(self, tren_list):
        """Procesează trenurile secvențial"""
        logger.info(f"Procesare {len(tren_list)} trenuri...")
        
        results = []
        
        for i, tren_nr in enumerate(tren_list, 1):
            logger.info(f"[{i}/{len(tren_list)}] Procesare tren {tren_nr}")
            result = self.get_tren_info(tren_nr)
            if result:
                results.append(result)
            
            if i < len(tren_list):
                time.sleep(1)
        
        logger.info(f"Procesare completă: {len(results)}/{len(tren_list)} trenuri extrase")
        return results

    def create_fallback_result(self, tren_nr, reason=""):
        """Creează un rezultat fallback"""
        current_time = self.round_time_to_15min(datetime.now().strftime("%H:%M"))
        checkpoint = f"{current_time};0min;{reason};Unknown"
        return f"{tren_nr}: Unknown--Unknown--{checkpoint}"

    def round_time_to_15min(self, time_str):
        """Rotunjește ora la 15 minute"""
        try:
            time_obj = datetime.strptime(time_str, "%H:%M")
            minute = (time_obj.minute // 15) * 15
            rounded = time_obj.replace(minute=minute, second=0, microsecond=0)
            return rounded.strftime("%H:%M")
        except:
            return datetime.now().strftime("%H:%M")

    def save_results(self, results, filename=None):
        """Salvează rezultatele în formatul exact cerut - RESCRIE fișierul"""
        if not filename:
            filename = f"cfr_delays_{datetime.now().strftime('%Y-%m-%d')}.txt"
        
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                existing_content = f.read()
            trenuri = []
            content_trenuri = []
            for line in existing_content.splitlines():
                trenuri.append(line.split(":")[0])
                content_trenuri.append(line.strip(":")[1])
        except Exception as e:
            logger.error(f"✗ Eroare la citire fișier: {e}")
            return None

        try:
            # RESCRIE întregul fișier de fiecare dată
            with open(filename, 'w', encoding='utf-8') as f:
                # Header simplu
                f.write(f"# Update: {datetime.now().isoformat()}\n")
                # Scrie fiecare tren pe o linie separată în formatul cerut
                for i in range(len(results)):
                    if results[i].split(":")[0] == trenuri[i]:
                        content_trenuri.append(results[i].strip(":")[1])
                    else:
                        raise ValueError("Numerele trenurilor nu se potrivesc!")
                    f.write(f"{trenuri[i]}:{content_trenuri[i]}\n")

            logger.info(f"✓ Fișier rescris: {filename} ({len(results)} trenuri)")
            return filename
        except Exception as e:
            logger.error(f"✗ Eroare la salvare fișier: {e}")
            return None
        except ValueError as e:
            logger.error(f"✗ Eroare la salvare fișier, nu se potrivesc trenurile: {e}")
            return None

    def close(self):
        """Închide driver-ul"""
        if self.driver:
            self.driver.quit()
            logger.info("✓ Driver închis")

def run_monitoring_job():
    """Funcția care rulează la fiecare 15 minute"""
    logger.info("=== ÎNCEPE MONITORIZARE CFR ===")
    
    # Lista de trenuri
    tren_list = [
        '9160', '4610', '400', '401', '402', 
        '403', '404', '405', '406', '407',
        '408', '409', '410', '411', '412'
    ]
    
    monitor = None
    try:
        monitor = CFRMonitor(headless=True)
        results = monitor.process_tren_list_sequential(tren_list)
        
        # SALVARE cu rescriere fișier
        monitor.save_results(results)
        
        logger.info(f"✅ Monitorizare completă: {len(results)} trenuri salvate")
        
    except Exception as e:
        logger.error(f"❌ Eroare la monitorizare: {e}")
    finally:
        if monitor:
            monitor.close()

def start_scheduler():
    """Pornește scheduler-ul pentru rulare la fiecare 15 minute"""
    scheduler = BackgroundScheduler()
    
    # Rulează imediat la start
    scheduler.add_job(run_monitoring_job, 'date', run_date=datetime.now())
    
    # Programează la fiecare 15 minute
    trigger = CronTrigger(minute='0,15,30,45')
    scheduler.add_job(run_monitoring_job, trigger)
    
    scheduler.start()
    logger.info("✓ Scheduler pornit - rulează la minutele 00, 15, 30, 45")
    
    return scheduler

def main():
    """Funcția principală"""
    print("=== MONITOR CFR - Rulează la fiecare 15 minute ===")
    print("Format fișier: <nr_tren>: <plecare>--<sosire>--<ora>;<intarziere>;<locatie>;<unde_trebuia_sa_fie>")
    
    scheduler = None
    try:
        scheduler = start_scheduler()
        
        while True:
            time.sleep(1)
            
    except KeyboardInterrupt:
        print("\n⏹️  Oprire monitor CFR...")
        if scheduler:
            scheduler.shutdown()
        print("✅ Monitor oprit")

if __name__ == "__main__":
    main()
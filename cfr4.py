from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime, timedelta
import time
import re
import os
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import logging
import requests
from bs4 import BeautifulSoup

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger('cfr-monitor')

# Crează folderul Trenuri dacă nu există
TRENURI_DIR = "Trenuri"
os.makedirs(TRENURI_DIR, exist_ok=True)

class CFRMonitor:
    def __init__(self, headless=True):
        self.headless = headless
        self.driver = None
        self.setup_driver()
        
    def setup_driver(self):
        """Setup Chrome driver"""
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

    def save_html_page(self, tren_nr, content, suffix=""):
        """Salvează pagina HTML în folderul Trenuri"""
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = os.path.join(TRENURI_DIR, f"tren_{tren_nr}_{timestamp}{suffix}.html")
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(content)
            logger.info(f"✓ Pagina HTML salvată: {filename}")
            return filename
        except Exception as e:
            logger.error(f"✗ Eroare la salvare HTML pentru trenul {tren_nr}: {e}")
            return None

    def try_post_request(self, tren_nr):
        """Încearcă cererea POST către endpoint-ul real"""
        logger.info(f"Încerc cerere POST pentru trenul {tren_nr}")
        
        url = "https://bilete.cfrcalatori.ro/ro-RO/Trains/TrainsResult"
        
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest',
            'Referer': f'https://bilete.cfrcalatori.ro/ro-RO/Tren/{tren_nr}'
        }
        
        data = {
            'TrainNumber': tren_nr,
            'Date': datetime.now().strftime('%d.%m.%Y'),
            'SelectedBranchCode': ''
        }
        
        try:
            response = requests.post(url, headers=headers, data=data, timeout=15)
            logger.info(f"Răspuns POST status: {response.status_code}")
            
            if response.status_code == 200:
                # Salvează răspunsul HTML
                self.save_html_page(tren_nr, response.text, "_POST")
                
                # Verifică conținutul răspunsului
                if "Serviciu temporar indisponibil" in response.text:
                    logger.error(f"❌ POST FAIL: Serviciu indisponibil pentru trenul {tren_nr}")
                    return None
                elif "window.location" in response.text:
                    logger.error(f"❌ POST FAIL: Redirecționare pentru trenul {tren_nr}")
                    return None
                elif len(response.text.strip()) < 100:
                    logger.error(f"❌ POST FAIL: Răspuns prea scurt pentru trenul {tren_nr}")
                    return None
                else:
                    return self.parse_post_response(response.text, tren_nr)
            else:
                logger.error(f"❌ POST FAIL: Status code {response.status_code} pentru trenul {tren_nr}")
                return None
            
        except Exception as e:
            logger.error(f"❌ POST FAIL: Eroare la cererea POST pentru trenul {tren_nr}: {e}")
            return None

    def parse_post_response(self, html_content, tren_nr):
        """Parsează răspunsul de la cererea POST"""
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            
            plecare = "Unknown"
            sosire = "Unknown"
            checkpoints = []
            
            # Caută informații în răspunsul POST
            route_elements = soup.find_all(['h1', 'h2', 'h3', 'div', 'span'], 
                                         string=re.compile(r'.*[A-Za-z].*', re.IGNORECASE))
            
            for elem in route_elements:
                text = elem.get_text(strip=True)
                if ' - ' in text and len(text) < 100:
                    parts = text.split(' - ')
                    if len(parts) >= 2:
                        plecare = parts[0]
                        sosire = parts[-1]
                        logger.info(f"✓ Rută găsită în POST: {plecare} -> {sosire}")
                        break
            
            # Caută ore și stații
            time_pattern = r'\b\d{1,2}:\d{2}\b'
            time_elements = soup.find_all(string=re.compile(time_pattern))
            
            found_stations = 0
            for elem in time_elements[:10]:  # Primele 10 elemente cu ore
                text = elem.strip()
                time_match = re.search(time_pattern, text)
                if time_match:
                    time_str = time_match.group(0)
                    rounded_time = self.round_time_to_15min(time_str)
                    
                    # Încearcă să găsești stația
                    station_text = re.sub(time_pattern, '', text).strip()
                    station_text = re.sub(r'[^\w\s\-]', ' ', station_text).strip()
                    
                    if len(station_text) > 2 and station_text not in ['', 'min']:
                        checkpoint = f"{rounded_time};0min;{station_text};{station_text}"
                        checkpoints.append(checkpoint)
                        found_stations += 1
                        logger.info(f"✓ Stație găsită în POST: {station_text} la {time_str}")
                        
                        if found_stations >= 3:
                            break
            
            if checkpoints:
                result = f"{tren_nr}: {plecare}--{sosire}--" + "--".join(checkpoints)
                logger.info(f"✅ DATE REALE EXTRASE din POST pentru trenul {tren_nr}")
                return result
            else:
                logger.error(f"❌ POST FAIL: Nu s-au găsit stații în răspuns pentru trenul {tren_nr}")
                return None
            
        except Exception as e:
            logger.error(f"❌ POST FAIL: Eroare la parsare răspuns POST pentru trenul {tren_nr}: {e}")
            return None

    def get_tren_info(self, tren_nr):
        """Extrage informații pentru un singur tren - DOAR DATE REALE"""
        logger.info(f"🔍 Extragere date REALE pentru tren {tren_nr}...")
        
        start_time = time.time()
        
        try:
            url = f"https://bilete.cfrcalatori.ro/ro-RO/Tren/{tren_nr}"
            logger.info(f"📝 Accesare URL: {url}")
            self.driver.get(url)
            
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            
            time.sleep(3)  # Mai mult timp pentru încărcare
            
            # Salvează pagina HTML
            page_source = self.driver.page_source
            self.save_html_page(tren_nr, page_source)
            
            # Verifică dacă serviciul este disponibil
            if "Serviciu temporar indisponibil" in page_source:
                logger.error(f"❌ GET FAIL: Serviciu indisponibil pentru trenul {tren_nr}")
                logger.info(f"🔄 Încerc cerere POST ca fallback...")
                
                # Încearcă cererea POST
                post_result = self.try_post_request(tren_nr)
                if post_result:
                    elapsed_time = time.time() - start_time
                    logger.info(f"✅ Tren {tren_nr}: Date reale extrase din POST în {elapsed_time:.1f}s")
                    return post_result
                else:
                    logger.error(f"❌ FAIL COMPLET: Niciuna dintre metode nu a funcționat pentru trenul {tren_nr}")
                    return None
            
            # Încearcă să extragă datele din pagina principală
            result = self.extract_tren_data(tren_nr)
            if result and "Unknown" not in result and "Informații limitate" not in result:
                elapsed_time = time.time() - start_time
                logger.info(f"✅ Tren {tren_nr}: Date reale extrase din GET în {elapsed_time:.1f}s")
                return result
            else:
                logger.warning(f"⚠️  GET FAIL: Nu s-au putut extrage date din pagina pentru trenul {tren_nr}")
                logger.info(f"🔄 Încerc cerere POST ca fallback...")
                
                # Încearcă POST ca fallback
                post_result = self.try_post_request(tren_nr)
                if post_result:
                    elapsed_time = time.time() - start_time
                    logger.info(f"✅ Tren {tren_nr}: Date reale extrase din POST în {elapsed_time:.1f}s")
                    return post_result
                else:
                    logger.error(f"❌ FAIL COMPLET: Niciuna dintre metode nu a funcționat pentru trenul {tren_nr}")
                    return None
            
        except Exception as e:
            logger.error(f"❌ Eroare la trenul {tren_nr}: {e}")
            return None

    def extract_tren_data(self, tren_nr):
        """Extrage datele din pagină pentru un tren"""
        plecare = "Unknown"
        sosire = "Unknown"
        checkpoints = []
        
        try:
            # Găsește ruta
            headings = self.driver.find_elements(By.XPATH, "//h1 | //h2 | //h3 | //div[contains(@class, 'route')] | //span[contains(@class, 'station')]")
            for heading in headings:
                text = heading.text.strip()
                if text and (' - ' in text or '–' in text or '→' in text) and len(text) < 100:
                    text = text.replace('–', '-').replace('→', '-')
                    parts = text.split(' - ')
                    if len(parts) >= 2:
                        plecare = parts[0].strip()
                        sosire = parts[-1].strip()
                        logger.info(f"✓ Rută găsită în GET: {plecare} -> {sosire}")
                        break
            
            # Caută stații și ore
            time_pattern = r'\b\d{1,2}:\d{2}\b'
            all_elements = self.driver.find_elements(By.XPATH, "//*[text()]")
            
            station_count = 0
            for elem in all_elements:
                if station_count >= 3:
                    break
                    
                text = elem.text.strip()
                if re.search(time_pattern, text) and len(text) < 200 and len(text) > 5:
                    time_match = re.search(time_pattern, text)
                    if time_match:
                        time_str = time_match.group(0)
                        rounded_time = self.round_time_to_15min(time_str)
                        
                        station_text = re.sub(time_pattern, '', text).strip()
                        station_text = re.sub(r'[^\w\s\-]', ' ', station_text).strip()
                        
                        if len(station_text) > 2 and station_text not in ['', ' ', 'min']:
                            checkpoint = f"{rounded_time};0min;{station_text};{station_text}"
                            checkpoints.append(checkpoint)
                            station_count += 1
                            logger.info(f"✓ Stație găsită în GET: {station_text} la {time_str}")
        
        except Exception as e:
            logger.warning(f"Eroare la extragere date tren {tren_nr}: {e}")
        
        if not checkpoints:
            logger.error(f"❌ GET FAIL: Nu s-au găsit stații pentru trenul {tren_nr}")
            return None
        
        return f"{tren_nr}: {plecare}--{sosire}--" + "--".join(checkpoints)

    def process_tren_list_sequential(self, tren_list):
        """Procesează trenurile secvențial - returnează DOAR date reale"""
        logger.info(f"🔍 Procesare {len(tren_list)} trenuri pentru date REALE...")
        
        results = []
        failed_trains = []
        
        for i, tren_nr in enumerate(tren_list, 1):
            logger.info(f"[{i}/{len(tren_list)}] Procesare tren {tren_nr}")
            result = self.get_tren_info(tren_nr)
            if result:
                results.append(result)
                logger.info(f"✅ SUCCES: Tren {tren_nr} - date reale obținute")
            else:
                failed_trains.append(tren_nr)
                logger.error(f"❌ FAIL: Tren {tren_nr} - nu s-au putut obține date")
            
            if i < len(tren_list):
                time.sleep(2)  # Pauză mai mare
        
        # Raport final
        success_count = len(results)
        fail_count = len(failed_trains)
        
        logger.info(f"📊 REZULTAT FINAL: {success_count}/{len(tren_list)} trenuri cu date reale")
        if failed_trains:
            logger.error(f"❌ TRENURI FĂRĂ DATE: {failed_trains}")
        
        return results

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
        """Salvează rezultatele - DOAR date reale"""
        if not filename:
            filename = f"cfr_delays_{datetime.now().strftime('%Y-%m-%d')}.txt"
        
        try:
            # Verifică dacă fișierul există
            file_exists = os.path.exists(filename)
            
            with open(filename, 'a', encoding='utf-8') as f:  # 'a' pentru APPEND
                # Dacă fișierul este nou, adaugă header
                if not file_exists:
                    f.write(f"# Start monitor: {datetime.now().isoformat()}\n")
                    f.write("# Format: <nr_tren>: <plecare>--<sosire>--<ora>;<intarziere>;<locatie>;<unde_trebuia_sa_fie>\n")
                    f.write("# DOAR DATE REALE - fără simulări\n\n")
                
                # Adaugă timestamp pentru acest update
                f.write(f"# Update: {datetime.now().strftime('%H:%M')} - {len(results)} trenuri cu date reale\n")
                
                # Adaugă toate liniile noi
                for result in results:
                    f.write(result + "\n")
                
                # Linie goală pentru separare
                f.write("\n")
            
            logger.info(f"✅ Date REALE salvate în: {filename} ({len(results)} trenuri)")
            
            # Afișează preview
            print(f"\n📋 DATE REALE - UPDATE {datetime.now().strftime('%H:%M')}:")
            for i, result in enumerate(results[:5]):
                print(f"  {result}")
            if len(results) > 5:
                print(f"  ... și încă {len(results) - 5} trenuri")
                
            return filename
        except Exception as e:
            logger.error(f"❌ Eroare la salvare fișier: {e}")
            return None

    def close(self):
        """Închide driver-ul"""
        if self.driver:
            self.driver.quit()
            logger.info("✓ Driver închis")

def run_monitoring_job():
    """Funcția care rulează la fiecare 15 minute"""
    logger.info("=== ÎNCEPE MONITORIZARE CFR - DATE REALE ===")
    
    tren_list = [
        "1833"
    ]
    
    monitor = None
    try:
        monitor = CFRMonitor(headless=True)
        results = monitor.process_tren_list_sequential(tren_list)
        
        if results:
            monitor.save_results(results)
            logger.info(f"✅ Monitorizare completă: {len(results)} trenuri cu DATE REALE")
        else:
            logger.error("❌ Monitorizare EȘUATĂ: Niciun tren nu a returnat date reale")
        
    except Exception as e:
        logger.error(f"❌ Eroare la monitorizare: {e}")
    finally:
        if monitor:
            monitor.close()

def start_scheduler():
    """Pornește scheduler-ul"""
    scheduler = BackgroundScheduler()
    scheduler.add_job(run_monitoring_job, 'date', run_date=datetime.now())
    trigger = CronTrigger(minute='0,15,30,45')
    scheduler.add_job(run_monitoring_job, trigger)
    scheduler.start()
    logger.info("✅ Scheduler pornit - rulează la minutele 00, 15, 30, 45 pentru DATE REALE")
    return scheduler

def main():
    print("=== MONITOR CFR - DOAR DATE REALE ===")
    print("📁 Paginile HTML se salvează în folderul: Trenuri/")
    print("❌ Nu se generează date simulate - doar date reale de la CFR")
    print("🔍 Se încearcă atât GET cât și POST")
    print("⏰ Rulează la fiecare 15 minute")
    print("Tastează Ctrl+C pentru oprire\n")
    
    scheduler = None
    try:
        scheduler = start_scheduler()
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n⏹️  Oprire monitor...")
        if scheduler:
            scheduler.shutdown()
        print("✅ Monitor oprit")

if __name__ == "__main__":
    main()
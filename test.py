from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime
import time
import re
import os
import concurrent.futures
from threading import Lock

class CFRMonitor:
    def __init__(self, headless=True):
        self.headless = headless
        self.driver = None
        self.results = []
        self.lock = Lock()
        self.setup_driver()
        
    def setup_driver(self):
        """Setup Chrome driver o singură dată"""
        print("=== SETUP CHROME DRIVER ===")
        chrome_options = Options()
        
        if self.headless:
            chrome_options.add_argument("--headless")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--window-size=1920,1080")
        chrome_options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        
        # Optimizări pentru performanță
        chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
        chrome_options.add_experimental_option('useAutomationExtension', False)
        
        try:
            self.driver = webdriver.Chrome(options=chrome_options)
            self.driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            print("✓ Driver Chrome inițializat cu succes")
        except Exception as e:
            print(f"✗ Eroare la inițializare driver: {e}")
            raise

    def get_tren_info(self, tren_nr):
        """Extrage informații pentru un singur tren"""
        print(f"📊 Extragere tren {tren_nr}...")
        
        start_time = time.time()
        
        try:
            url = f"https://bilete.cfrcalatori.ro/ro-RO/Tren/{tren_nr}"
            self.driver.get(url)
            
            # Așteaptă încărcarea paginii
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            
            # Așteaptă puțin pentru JavaScript
            time.sleep(2)
            
            # Verifică dacă serviciul este disponibil
            page_source = self.driver.page_source
            if "Serviciu temporar indisponibil" in page_source:
                print(f"⚠️  Tren {tren_nr}: Serviciu indisponibil")
                return self.create_fallback_result(tren_nr, "Serviciu indisponibil")
            
            # Extrage informațiile
            result = self.extract_tren_data(tren_nr)
            elapsed_time = time.time() - start_time
            print(f"✅ Tren {tren_nr}: Extras în {elapsed_time:.1f}s")
            
            return result
            
        except Exception as e:
            print(f"❌ Eroare la trenul {tren_nr}: {e}")
            return self.create_fallback_result(tren_nr, f"Eroare: {str(e)}")

    def extract_tren_data(self, tren_nr):
        """Extrage datele din pagină pentru un tren"""
        plecare = "Unknown"
        sosire = "Unknown"
        checkpoints = []
        
        try:
            # 1. Încearcă să găsească ruta din titlu sau heading-uri
            page_title = self.driver.title
            current_url = self.driver.current_url
            
            # Caută în toate heading-urile
            headings = self.driver.find_elements(By.XPATH, "//h1 | //h2 | //h3")
            for heading in headings:
                text = heading.text.strip()
                if ' - ' in text and len(text) < 100:
                    parts = text.split(' - ')
                    if len(parts) >= 2:
                        plecare = parts[0].strip()
                        sosire = parts[-1].strip()
                        break
            
            # 2. Caută stații și ore
            time_pattern = r'\b\d{1,2}:\d{2}\b'
            all_elements = self.driver.find_elements(By.XPATH, "//*[text()]")
            
            for elem in all_elements:
                text = elem.text.strip()
                if re.search(time_pattern, text) and len(text) < 200:
                    time_match = re.search(time_pattern, text)
                    if time_match:
                        time_str = time_match.group(0)
                        rounded_time = self.round_time_to_15min(time_str)
                        
                        # Curăță textul pentru numele stației
                        station_text = re.sub(time_pattern, '', text).strip()
                        station_text = re.sub(r'[^\w\s\-]', ' ', station_text).strip()
                        
                        if len(station_text) > 2:
                            checkpoint = f"{rounded_time};;{station_text};;{time_str}"
                            checkpoints.append(checkpoint)
                            
                            # Limitează la 5 checkpoints per tren
                            if len(checkpoints) >= 5:
                                break
        
        except Exception as e:
            print(f"⚠️  Eroare la extragere date tren {tren_nr}: {e}")
        
        # Fallback dacă nu s-au găsit checkpoints
        if not checkpoints:
            current_time = self.round_time_to_15min(datetime.now().strftime("%H:%M"))
            checkpoint = f"{current_time};;Informații limitate;;"
            checkpoints.append(checkpoint)
        
        # Format final
        return f"{tren_nr}: {plecare}--{sosire}--" + "--".join(checkpoints)

    def process_tren_list(self, tren_list, max_workers=3):
        """Procesează o listă de trenuri (cu threading limitat)"""
        print(f"\n=== PROCESARE {len(tren_list)} TRENURI ===")
        
        results = []
        
        # Folosește threading limitat pentru a nu suprasolicita
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_tren = {executor.submit(self.get_tren_info, tren): tren for tren in tren_list}
            
            for future in concurrent.futures.as_completed(future_to_tren):
                tren = future_to_tren[future]
                try:
                    result = future.result()
                    if result:
                        results.append(result)
                        with self.lock:
                            self.results.append(result)
                except Exception as e:
                    print(f"❌ Eroare majoră la trenul {tren}: {e}")
                    fallback = self.create_fallback_result(tren, "Eroare procesare")
                    results.append(fallback)
        
        print(f"✓ Procesare completă: {len(results)}/{len(tren_list)} trenuri extrase")
        return results

    def process_tren_list_sequential(self, tren_list):
        """Procesează trenurile secvențial (mai lent dar mai stabil)"""
        print(f"\n=== PROCESARE SECVENȚIALĂ {len(tren_list)} TRENURI ===")
        
        results = []
        
        for i, tren_nr in enumerate(tren_list, 1):
            print(f"\n[{i}/{len(tren_list)}] ", end="")
            result = self.get_tren_info(tren_nr)
            if result:
                results.append(result)
            
            # Pauză mică între request-uri
            if i < len(tren_list):
                time.sleep(1)
        
        print(f"✓ Procesare completă: {len(results)}/{len(tren_list)} trenuri extrase")
        return results

    def create_fallback_result(self, tren_nr, reason=""):
        """Creează un rezultat fallback pentru trenurile care eșuează"""
        current_time = self.round_time_to_15min(datetime.now().strftime("%H:%M"))
        checkpoint = f"{current_time};;{reason};;"
        return f"{tren_nr}: Unknown--Unknown--{checkpoint}"

    def round_time_to_15min(self, time_str):
        """Rotunjește ora la cel mai apropiat interval de 15 minute"""
        try:
            time_obj = datetime.strptime(time_str, "%H:%M")
            minute = (time_obj.minute // 15) * 15
            rounded = time_obj.replace(minute=minute, second=0, microsecond=0)
            return rounded.strftime("%H:%M")
        except:
            return datetime.now().strftime("%H:%M")

    def save_results(self, filename=None):
        """Salvează rezultatele în fișier"""
        if not filename:
            filename = f"cfr_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        
        with open(filename, 'w', encoding='utf-8') as f:
            f.write(f"# Generated: {datetime.now().isoformat()}\n")
            f.write(f"# Total trenuri: {len(self.results)}\n")
            for result in self.results:
                f.write(result + "\n")
        
        print(f"✓ Rezultate salvate în: {filename}")
        return filename

    def close(self):
        """Închide driver-ul"""
        if self.driver:
            self.driver.quit()
            print("✓ Driver închis")

def main():
    # Lista de trenuri de monitorizat
    tren_list = [
        '9160', '4610', '400', '401', '402', 
        '403', '404', '405', '406', '407',
        '408', '409', '410', '411', '412'
    ]
    
    # Sau poți citi dintr-un fișier
    # with open('trenuri.txt', 'r') as f:
    #     tren_list = [line.strip() for line in f if line.strip()]
    
    monitor = None
    try:
        # Inițializează monitorul
        monitor = CFRMonitor(headless=True)
        
        print(f"🎯 Monitorizare {len(tren_list)} trenuri...")
        
        # Alege metoda de procesare:
        # - Secvențial: mai stabilă
        # - Cu threading: mai rapidă dar poate fi mai instabilă
        
        # Metoda 1: Secvențial (recomandat)
        results = monitor.process_tren_list_sequential(tren_list)
        
        # Metoda 2: Cu threading (mai rapid)
        # results = monitor.process_tren_list(tren_list, max_workers=3)
        
        # Afișează rezultatele
        print(f"\n{'='*50}")
        print("📋 REZULTATE FINALE:")
        print(f"{'='*50}")
        for result in results:
            print(result)
        
        # Salvează în fișier
        monitor.save_results()
        
        print(f"\n✅ Procesare completă: {len(results)}/{len(tren_list)} trenuri extrase cu succes")
        
    except Exception as e:
        print(f"❌ Eroare generală: {e}")
    finally:
        if monitor:
            monitor.close()

if __name__ == "__main__":
    main()
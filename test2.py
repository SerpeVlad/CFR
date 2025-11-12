from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime
import time
import re
import os

def debug_selenium_setup():
    """Debug setup-ul Selenium"""
    print("=== DEBUG SELENIUM SETUP ===")
    
    # Verifică dacă Chrome este instalat
    try:
        chrome_path = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
        if os.path.exists(chrome_path):
            print("✓ Chrome găsit la:", chrome_path)
        else:
            print("✗ Chrome NU este găsit la calea așteptată")
    except Exception as e:
        print(f"✗ Eroare la verificare Chrome: {e}")
    
    return True

def get_tren_info_selenium_debug(tren_nr='9160'):
    """Folosește Selenium cu debugging detaliat"""
    
    print(f"\n=== ÎNCEPE EXTRACTARE TREN {tren_nr} ===")
    
    # Setup Chrome options
    chrome_options = Options()
    print("1. Configurare Chrome options...")
    
    # Comentează headless pentru a vedea browser-ul
    # chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36")
    
    print("2. Inițializare driver Chrome...")
    try:
        driver = webdriver.Chrome(options=chrome_options)
        print("✓ Driver Chrome inițializat cu succes")
    except Exception as e:
        print(f"✗ Eroare la inițializare driver: {e}")
        return None
    
    try:
        url = f"https://bilete.cfrcalatori.ro/ro-RO/Tren/{tren_nr}"
        print(f"3. Accesare URL: {url}")
        
        driver.get(url)
        print("✓ URL accesat")
        
        # Așteaptă încărcarea paginii
        print("4. Așteptare încărcare pagină...")
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        print("✓ Pagină încărcată")
        
        # Așteaptă puțin mai mult pentru JavaScript
        print("5. Așteptare JavaScript suplimentară...")
        time.sleep(3)
        
        # Obține titlul paginii
        page_title = driver.title
        print(f"6. Titlul paginii: '{page_title}'")
        
        # Obține URL-ul curent (poate fi redirecționat)
        current_url = driver.current_url
        print(f"7. URL curent: '{current_url}'")
        
        # Verifică dacă am fost redirecționat
        if current_url != url:
            print("⚠️  S-a produs o redirecționare!")
        
        # Obține sursa paginii
        print("8. Obținere sursă pagină...")
        page_source = driver.page_source
        print(f"✓ Sursă pagină obținută ({len(page_source)} caractere)")
        
        # Salvează HTML-ul pentru analiză
        filename = f'selenium_debug_{tren_nr}_{datetime.now().strftime("%H%M%S")}.html'
        with open(filename, 'w', encoding='utf-8') as f:
            f.write(page_source)
        print(f"✓ Pagină salvată în: {filename}")
        
        # Debug: verifică conținutul paginii
        print("\n=== ANALIZĂ CONȚINUT PAGINĂ ===")
        
        # Verifică mesaje de eroare
        if "Serviciu temporar indisponibil" in page_source:
            print("✗ SERVICIU INDISPONIBIL detectat în pagină")
        else:
            print("✓ Nu s-a detectat mesaj de indisponibilitate")
            
        if "ServiceTemporarilyUnavailable" in page_source:
            print("✗ SERVICE UNAVAILABLE detectat în pagină")
        else:
            print("✓ Nu s-a detectat service unavailable")
        
        # Caută elemente specifice
        print("\n=== CAUTĂ ELEMENTE SPECIFICE ===")
        
        # 1. Toate elementele h1, h2, h3
        headings = driver.find_elements(By.XPATH, "//h1 | //h2 | //h3")
        print(f"9. Heading-uri găsite ({len(headings)}):")
        for i, heading in enumerate(headings):
            text = heading.text.strip()
            if text:
                print(f"   H{i+1}: '{text}'")
        
        # 2. Toate tabelele
        tables = driver.find_elements(By.TAG_NAME, "table")
        print(f"10. Tabele găsite ({len(tables)}):")
        for i, table in enumerate(tables):
            print(f"   Tabel {i+1}: {table.get_attribute('class')} - {table.text[:100]}...")
        
        # 3. Elemente cu clase interesante
        interesting_classes = ['tren', 'train', 'station', 'delay', 'time', 'route', 'result']
        print("11. Elemente cu clase interesante:")
        for class_name in interesting_classes:
            elements = driver.find_elements(By.CLASS_NAME, class_name)
            if elements:
                print(f"   Clasa '{class_name}': {len(elements)} elemente")
                for elem in elements[:2]:  # primele 2
                    print(f"     - '{elem.text[:50]}'")
        
        # 4. Toate butoanele și input-urile
        buttons = driver.find_elements(By.TAG_NAME, "button")
        inputs = driver.find_elements(By.TAG_NAME, "input")
        print(f"12. Butoane: {len(buttons)}, Input-uri: {len(inputs)}")
        
        # 5. Screenshot pentru vizualizare
        print("13. Captură ecran...")
        screenshot_file = f'selenium_screenshot_{tren_nr}.png'
        driver.save_screenshot(screenshot_file)
        print(f"✓ Screenshot salvat: {screenshot_file}")
        
        # Încearcă extragerea datelor
        print("\n=== ÎNCEARCĂ EXTRAGERE DATE ===")
        result = extract_from_selenium_page_debug(driver, tren_nr)
        
        return result
        
    except Exception as e:
        print(f"✗ Eroare majoră în Selenium: {e}")
        import traceback
        traceback.print_exc()
        return None
    finally:
        print("14. Închidere driver...")
        driver.quit()
        print("✓ Driver închis")

def extract_from_selenium_page_debug(driver, tren_nr):
    """Extrage informații cu debugging detaliat"""
    
    print("=== EXTRACT FROM PAGE ===")
    
    plecare = "Unknown"
    sosire = "Unknown"
    checkpoints = []
    
    # Încearcă să găsești informații despre rută
    print("A. Caută informații rută...")
    try:
        # Caută în toate elementele care ar putea conține ruta
        possible_route_elements = driver.find_elements(By.XPATH, "//*[contains(text(), '-')]")
        route_candidates = []
        
        for elem in possible_route_elements:
            text = elem.text.strip()
            if text and ' - ' in text and len(text) < 100:
                route_candidates.append(text)
                print(f"   Candidat rută: '{text}'")
        
        if route_candidates:
            plecare, sosire = route_candidates[0].split(' - ', 1)
            print(f"   ✓ Rută găsită: {plecare} -> {sosire}")
    except Exception as e:
        print(f"   ✗ Eroare la căutare rută: {e}")
    
    # Caută stații și ore
    print("B. Caută stații și ore...")
    try:
        # Caută toate elementele care conțin ore
        time_pattern = r'\b\d{1,2}:\d{2}\b'
        all_elements = driver.find_elements(By.XPATH, "//*[text()]")
        time_elements_found = []
        
        for elem in all_elements:
            text = elem.text.strip()
            if re.search(time_pattern, text) and len(text) < 200:
                time_elements_found.append(text)
                if len(time_elements_found) <= 5:  # primele 5
                    print(f"   Element cu oră: '{text}'")
        
        print(f"   Total elemente cu ore găsite: {len(time_elements_found)}")
        
        # Procesează elementele găsite
        for i, text in enumerate(time_elements_found[:10]):  # primele 10
            time_match = re.search(time_pattern, text)
            if time_match:
                time_str = time_match.group(0)
                rounded_time = round_time_to_15min(time_str)
                
                # Încercă să extragi numele stației
                station_text = re.sub(time_pattern, '', text).strip()
                station_text = re.sub(r'[^\w\s\-]', ' ', station_text).strip()
                
                if len(station_text) > 2:
                    checkpoint = f"{rounded_time};;{station_text};;{time_str}"
                    checkpoints.append(checkpoint)
                    print(f"   ✓ Checkpoint {i+1}: {checkpoint}")
    
    except Exception as e:
        print(f"   ✗ Eroare la căutare stații: {e}")
    
    # Fallback dacă nu s-au găsit checkpoints
    if not checkpoints:
        current_time = round_time_to_15min(datetime.now().strftime("%H:%M"))
        checkpoint = f"{current_time};;Nu s-au găsit date în pagină;;"
        checkpoints.append(checkpoint)
        print("   ⚠️  Folosit fallback - nicio informație găsită")
    
    # Format final
    result = f"{tren_nr}: {plecare}--{sosire}--" + "--".join(checkpoints)
    print(f"=== REZULTAT FINAL ===")
    print(f"'{result}'")
    
    return result

def round_time_to_15min(time_str):
    """Rotunjește ora la cel mai apropiat interval de 15 minute"""
    try:
        time_obj = datetime.strptime(time_str, "%H:%M")
        minute = (time_obj.minute // 15) * 15
        rounded = time_obj.replace(minute=minute, second=0, microsecond=0)
        return rounded.strftime("%H:%M")
    except:
        return datetime.now().strftime("%H:%M")

if __name__ == "__main__":
    print("=== SELENIUM DEBUG SCRIPT ===")
    
    # Debug setup
    debug_selenium_setup()
    
    # Rulează extractarea cu debugging
    result = get_tren_info_selenium_debug('9160')
    
    if result:
        print(f"\n🎉 EXTRACTARE REUȘITĂ:")
        print(result)
    else:
        print(f"\n❌ EXTRACTARE EȘUATĂ")
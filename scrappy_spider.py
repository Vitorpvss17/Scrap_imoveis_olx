# -*- coding: utf-8 -*-
"""
Scraper OLX (Selenium Manager + limpeza do PATH) – versão com tratamento de erros amigáveis
- Remove diretórios do PATH que contenham chromedriver antigo (ignora-os neste processo)
- Monta URL por estado/cidade/bairro
- Faz paginação opcional (?o=2, ?o=3...)
- Extrai Título e Preço (com fallbacks)
- Salva em TXT e CSV
- Usa Selenium Manager (NÃO precisa chromedriver no disco)
"""

import os
import csv
import unicodedata
from time import sleep
from urllib.parse import quote_plus

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from selenium.common.exceptions import (
    TimeoutException,
    WebDriverException,
    SessionNotCreatedException,
)


# ========= Helpers =========
def slugify(text: str) -> str:
    """Transforma 'Farolândia' -> 'farolandia', 'São Cristóvão' -> 'sao-cristovao'."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return "-".join(text.lower().split())


def build_olx_url(estado: str, cidade: str = "", bairro: str = "", page: int = 1) -> str:
    """
    Monta URL do tipo:
    - https://www.olx.com.br/imoveis/estado-se
    - https://www.olx.com.br/imoveis/estado-se/aracaju
    - https://www.olx.com.br/imoveis/estado-se/aracaju?q=farolandia
    - Com paginação: ...?o=2 (ou &o=2 se já houver query)
    """
    estado = (estado or "").lower().strip()
    cidade_slug = slugify(cidade) if cidade else ""
    bairro_q = quote_plus(bairro) if bairro else ""

    base = f"https://www.olx.com.br/imoveis/estado-{estado}"
    if cidade_slug:
        base += f"/{cidade_slug}"

    qs = []
    if bairro_q:
        qs.append(f"q={bairro_q}")
    if page and page > 1:
        qs.append(f"o={page}")

    if qs:
        sep = "&" if "?" in base else "?"
        base = base + sep + "&".join(qs)

    return base


def neutralize_path_chromedrivers(verbose: bool = True):
    """
    Remove do PATH quaisquer diretórios que contenham um 'chromedriver.exe' (Windows)
    ou 'chromedriver' (Linux/macOS), para que o Selenium Manager não use drivers antigos.
    Não altera arquivos no disco; apenas ajusta PATH para o processo atual.
    """
    exe_name = "chromedriver.exe" if os.name == "nt" else "chromedriver"
    paths = os.environ.get("PATH", "").split(os.pathsep)
    keep = []
    for p in paths:
        try:
            candidate = os.path.join(p, exe_name)
            if os.path.exists(candidate):
                if verbose:
                    print(f"⚠️ Ignorando chromedriver encontrado no PATH: {candidate}")
                # não inclui este diretório no PATH efetivo do processo
                continue
        except Exception:
            # se der algum erro ao acessar, mantém
            pass
        keep.append(p)
    os.environ["PATH"] = os.pathsep.join(keep)


def setup_driver(headless: bool = True) -> webdriver.Chrome:
    """
    Usa Selenium Manager (não precisa passar Service/executable_path).
    Antes, neutraliza drivers antigos no PATH para evitar conflito de versões.
    """
    neutralize_path_chromedrivers(verbose=True)

    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--lang=pt-BR")
    chrome_options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )

    # Sem Service(...): deixa o Selenium Manager resolver o driver
    driver = webdriver.Chrome(options=chrome_options)
    driver.set_page_load_timeout(60)
    return driver


def wait_results_ready(driver, timeout: int = 20):
    """
    Espera por seletores comuns da grade de resultados.
    Lança TimeoutException se não encontrar.
    """
    locators = [
        (By.XPATH, '//h2[contains(@class,"olx-adcard__title")]'),
        (By.XPATH, '//h3[contains(@class,"olx-adcard__price")]'),
        (By.XPATH, '//*[contains(@class,"ad-list") or contains(@class,"listing") or contains(@class,"ad-card")]'),
    ]
    wait = WebDriverWait(driver, timeout)
    last_exc = None
    for how, sel in locators:
        try:
            wait.until(EC.presence_of_element_located((how, sel)))
            return True
        except Exception as e:
            last_exc = e
    if last_exc:
        raise last_exc


def extract_cards(driver):
    """
    Extrai pares (titulo, preco) com seletores primários e fallback.
    Retorna lista de dicts: [{"titulo": ..., "preco": ...}, ...]
    """
    data = []

    # Estratégia 1: listas de títulos e preços (direto)
    titles = driver.find_elements(By.XPATH, '//h2[contains(@class,"olx-adcard__title")]')
    prices = driver.find_elements(By.XPATH, '//h3[contains(@class,"olx-adcard__price")]')

    if titles and prices and len(titles) == len(prices):
        for t, p in zip(titles, prices):
            data.append({"titulo": t.text.strip(), "preco": p.text.strip()})
        if data:
            return data

    # Estratégia 2: varrer "cards" e extrair internamente (mais resiliente)
    cards = driver.find_elements(
        By.XPATH, '//*[contains(@class,"adcard") or contains(@class,"ad-card") or contains(@class,"listing")]'
    )
    for card in cards:
        try:
            t_el = card.find_element(
                By.XPATH, './/h2[contains(@class,"title")] | .//h2[contains(@class,"olx-adcard__title")]'
            )
        except:
            t_el = None
        try:
            p_el = card.find_element(
                By.XPATH, './/h3[contains(@class,"price")] | .//h3[contains(@class,"olx-adcard__price")]'
            )
        except:
            p_el = None

        titulo = t_el.text.strip() if t_el else ""
        preco = p_el.text.strip() if p_el else ""
        if titulo or preco:
            data.append({"titulo": titulo, "preco": preco})

    return data


def write_txt(rows, path_txt="imoveis.txt"):
    with open(path_txt, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(f"{r.get('titulo','').strip()} - {r.get('preco','').strip()}{os.linesep}")


def write_csv(rows, path_csv="imoveis.csv"):
    file_exists = os.path.exists(path_csv)
    with open(path_csv, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["titulo", "preco"])
        if not file_exists:
            w.writeheader()
        for r in rows:
            w.writerow({"titulo": r.get("titulo", "").strip(), "preco": r.get("preco", "").strip()})


# ========= Parâmetros do scraping =========
estado = "se"             # ex: "se"
cidade = "aracaju"        # ex: "aracaju"
bairro = "Aruana"     # acentos ok; será normalizado na URL

max_pages = 1             # aumente para 2, 3... se quiser paginação
delay_between_pages = 1.5 # segundos


if __name__ == "__main__":
    driver = None
    try:
        print("Inicializando o Chrome via Selenium Manager...")
        driver = setup_driver(headless=True)

        # Log amigável das versões
        try:
            print("Chrome:", driver.capabilities.get("browserVersion"))
            cdv = driver.capabilities.get("chrome", {}).get("chromedriverVersion", "")
            print("ChromeDriver:", cdv.split(" ")[0] if cdv else "desconhecido")
        except Exception:
            pass

        all_rows = []
        for page in range(1, max_pages + 1):
            url = build_olx_url(estado=estado, cidade=cidade, bairro=bairro, page=page)
            print("🔗 URL:", url)
            driver.get(url)

            try:
                wait_results_ready(driver, timeout=20)
                # Pequenos scrolls ajudam a renderizar itens com lazy-load
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight*0.25);")
                sleep(0.6)
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight*0.6);")
                sleep(0.6)
            except TimeoutException:
                print("⚠️ Não identifiquei a grade de resultados no tempo esperado. Vou tentar extrair mesmo assim...")

            rows = extract_cards(driver)
            print(f"Página {page}: {len(rows)} itens")
            all_rows.extend(rows)
            sleep(delay_between_pages)

            # Se páginas seguintes vierem vazias, encerramos cedo
            if page > 1 and len(rows) == 0:
                print("Parece que não há mais resultados. Encerrando a paginação.")
                break

        if all_rows:
            write_txt(all_rows, "imoveis.txt")
            write_csv(all_rows, "imoveis.csv")
            print(f"✅ Coletados {len(all_rows)} itens. Salvos em imoveis.txt e imoveis.csv")
        else:
            print("⚠️ Nenhum item encontrado. Verifique os filtros (estado/cidade/bairro) e tente novamente.")

    except SessionNotCreatedException as e:
        print("❌ Erro ao criar sessão do ChromeDriver.")
        print("Possíveis causas:")
        print("- Selenium desatualizado (rode: pip install --upgrade selenium)")
        print("- Ambiente bloqueando o download automático do driver")
        print("- Ainda existe um chromedriver antigo sendo priorizado (ver 'where chromedriver')")
        print("Detalhes:", str(e))

    except WebDriverException as e:
        print("❌ Falha ao inicializar ou comunicar com o Chrome/WebDriver.")
        print("Sugestões:")
        print("- Verifique se o Google Chrome está instalado e atual")
        print("- Atualize o Selenium: pip install --upgrade selenium")
        print("- Tente rodar sem headless para depurar (headless=False)")
        print("Detalhes:", str(e))

    except TimeoutException as e:
        print("❌ A página demorou muito para carregar os resultados.")
        print("Sugestões:")
        print("- Verifique sua conexão")
        print("- Aumente o timeout em wait_results_ready()")
        print("- Reduza filtros muito restritivos (bairro muito específico)")
        print("Detalhes:", str(e))

    except Exception as e:
        print("❌ Ocorreu um erro inesperado durante a execução.")
        print("Detalhes:", str(e))

    finally:
        if driver is not None:
            driver.quit()
            print("Navegador fechado.")

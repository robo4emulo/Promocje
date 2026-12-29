"""
Збирає акції 1+1 та 2+2 з сайтів Biedronka, Lidl, Aldi, Rossmann (Польща).

Встановлення:
    pip install playwright
    playwright install chromium
Запуск:
    python promocje.py
    python promocje.py --stores biedronka lidl --show
"""
import argparse
import csv
import json
import re
import time
from datetime import date
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

# Стартові сторінки. Якщо знайдеш точнішу сторінку акцій, додай її сюди.
STORES = {
    "biedronka": ["https://www.biedronka.pl/pl"],
    "lidl": ["https://www.lidl.pl/"],
    "aldi": ["https://www.aldi.pl/"],
    "rossmann": ["https://www.rossmann.pl/promocje"],
}

# група 1: 1+1 або 2+2; без групи: другий товар за 1 zł
DEAL_PATTERN = (r"(?:^|(?<![\d+]))(?:(1\s*\+\s*1|2\s*\+\s*2)(?![\d+])"
                r"|(?:drug[ia]|2\.|2-g[ia]|2(?=\s+(?:szt|produkt|opak)))"
                r"(?:,?\s+(?:produkt|sztuka|szt\.?|opakowanie|opak\.?|artykuł|tańsz[ya]))*"
                r"\s+za\s+(?:1\s*zł|1,00\s*zł|złotówkę))")
DEAL = re.compile(DEAL_PATTERN, re.I)


def deal_name(match):
    return match.group(1).replace(" ", "") if match.group(1) else "2-й за 1 zł"


def rossmann_items(source, base):
    """Акції Rossmann лежать у даних сторінки, а не у видимому тексті."""
    items = []
    for block in source.replace('\\"', '"').split('"navigateUrl":"')[1:]:
        desc = re.search(r'"cmpDescription":"((?:[^"\\]|\\.)*)"', block)
        if not desc:
            continue
        try:
            text = json.loads(f'"{desc.group(1)}"')
        except ValueError:
            continue
        if not DEAL.search(text):
            continue
        path = block.split('"')[0]
        name = path.rstrip("/").split("/")[-1].split(",")[0].replace("-", " ")
        price = re.search(r'"price":([\d.]+)', block)
        cost = f"{price.group(1)} zł\n" if price else ""
        items.append({"text": f"{name}\n{cost}{text}", "link": urljoin(base, path)})
    return items

PROMO_LINK = re.compile(r"promoc|okazj|oferta|gratis|1-1|2-2|za-1", re.I)
MAX_PAGES = 15  # на один магазин

# Шукаємо найменші елементи з "1+1"/"2+2" і піднімаємось до картки товару.
EXTRACT_JS = r"""
(pattern) => {
  const re = new RegExp(pattern, 'i');
  const all = new RegExp(pattern, 'gi');
  const text = e => (e.innerText || e.getAttribute('alt') || '').trim();
  const skip = 'script, style, noscript, template';  // службовий код
  const hits = [...document.querySelectorAll('body *')].filter(e => !e.closest(skip) &&
    re.test(text(e)) && ![...e.children].some(c => !c.matches(skip) && re.test(text(c))));
  return hits.map(e => {
    let card = e;
    const count = t => (t.match(all) || []).length;
    // піднімаємось, поки в блоці лише одна акція: так захоплюється назва товару
    while (card.parentElement && card.parentElement !== document.body
           && text(card.parentElement).length <= 400
           && count(text(card.parentElement)) <= 1) card = card.parentElement;
    const alts = [...card.querySelectorAll('img[alt]')].map(i => i.alt.trim())
      .filter(Boolean).slice(0, 2);
    const a = card.closest('a') || card.querySelector('a');
    return {text: [...new Set([...alts, text(card)])].join('\n'), link: a ? a.href : ''};
  });
}
"""


def load(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    for _ in range(10):  # прокрутка для "лінивого" завантаження
        page.mouse.wheel(0, 2000)
        page.wait_for_timeout(500)


def promo_links(page, base):
    host = urlparse(base).netloc.removeprefix("www.")
    links = page.eval_on_selector_all(
        "a[href]", "els => els.map(a => [a.href, a.innerText])")
    found = []
    for href, label in links:
        url = urljoin(base, href).split("#")[0]
        if (urlparse(url).netloc.endswith(host) and PROMO_LINK.search(url + " " + label)
                and not re.search(r"rejestracja|logowanie", url, re.I)):
            found.append(url)
    return found


def scrape(page, store, starts):
    queue, seen, results = list(starts), set(), {}
    while queue and len(seen) < MAX_PAGES:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        print(f"  [{store}] {url}")
        try:
            load(page, url)
            items = page.evaluate(EXTRACT_JS, DEAL_PATTERN)
            if store == "rossmann":
                items += rossmann_items(page.content(), url)
            print(f"    заголовок: {page.title()!r}, збігів: {len(items)}")
            for item in items:
                match = DEAL.search(item["text"])
                if not match:
                    print(f"    пропущено: {item['text'][:200]!r}")
                    continue
                name = " | ".join(p.strip() for p in item["text"].splitlines() if p.strip())
                if len(name) > 500:  # довгий блок: лишаємо фрагмент навколо акції
                    pos = DEAL.search(name).start()
                    name = name[max(0, pos - 250):pos + 250]
                deal = deal_name(match)
                results.setdefault((deal, name), {
                    "date": date.today().isoformat(), "store": store, "deal": deal,
                    "description": name, "link": item["link"] or url})
            if url in starts:
                queue += promo_links(page, url)
        except Exception as e:
            print(f"  Помилка: {e}".splitlines()[0])
        time.sleep(1.5)  # не навантажуємо сайт
    return list(results.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stores", nargs="+", choices=STORES, default=list(STORES))
    ap.add_argument("--show", action="store_true", help="показувати вікно браузера")
    ap.add_argument("--out", default=f"promocje_{date.today()}.csv")
    args = ap.parse_args()

    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.show)
        page = browser.new_page(locale="pl-PL", viewport={"width": 1366, "height": 900})
        for store in args.stores:
            found = scrape(page, store, STORES[store])
            print(f"{store}: знайдено {len(found)}")
            rows += found
        browser.close()

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f, ["date", "store", "deal", "description", "link"], delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Збережено {len(rows)} акцій у {args.out}")


if __name__ == "__main__":
    main()

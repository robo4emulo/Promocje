"""Стежить за акціями на один товар: Alpro Barista Kokos."""
import re

PAGES = {
    "biedronka": ["https://www.biedronka.pl/pl"],
    "lidl": ["https://www.lidl.pl/q/search?q=alpro%20barista"],
    "aldi": ["https://www.aldi.pl/oferty.html"],
    "rossmann": ["https://www.rossmann.pl/szukaj?Search=alpro%20barista"],
}
PROMO = re.compile(r"gratis|promocj|taniej|-\s*\d+\s*%|za 1\s*zł|obniżk|najniższa cena", re.I)

JS = r"""
() => {
  const text = e => (e.innerText || e.getAttribute('alt') || '').trim();
  const hit = t => /alpro/i.test(t) && /kokos/i.test(t);
  return [...document.querySelectorAll('body *:not(script):not(style):not(noscript)')]
    .filter(e => hit(text(e)) && ![...e.children].some(c => !c.matches('script,style') && hit(text(c))))
    .map(e => {
      let card = e;
      while (card.parentElement && card.parentElement !== document.body
             && text(card.parentElement).length <= 350) card = card.parentElement;
      const a = card.closest('a') || card.querySelector('a');
      return {text: text(card).slice(0, 400), link: a ? a.href : ''};
    });
}
"""


def alpro_rows(browser):
    rows = {}
    page = browser.new_page(locale="pl-PL", viewport={"width": 1366, "height": 900})
    for store, urls in PAGES.items():
        for url in urls:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(4000)
                items = page.evaluate(JS)
                promos = [i for i in items if PROMO.search(i["text"])]
                print(f"[alpro] {store}: товар {len(items)}, з акцією {len(promos)}")
                for i in promos:
                    info = " | ".join(x.strip() for x in i["text"].splitlines() if x.strip())
                    price = re.search(r"(\d+[.,]\d{2})\s*zł", info)
                    rows[(store, info)] = {
                        "store": store, "deal": "⭐ Alpro", "name": "Alpro Barista Kokos",
                        "price": price.group(1) if price else "", "dates": "",
                        "description": info, "link": i["link"] or url}
            except Exception as e:
                print(f"[alpro] {store}: помилка {e}")
    page.close()
    return list(rows.values())

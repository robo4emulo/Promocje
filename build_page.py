"""Збирає акції та створює мобільну сторінку site/index.html."""
import html
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

from promocje import STORES, scrape

PAGE = """<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Акції 1+1 і 2+2</title><style>
:root{color-scheme:light dark}
body{font-family:system-ui,sans-serif;margin:0 auto;max-width:600px;padding:16px}
input,select{font-size:16px;padding:10px;width:100%;box-sizing:border-box;margin-bottom:8px}
article{border:1px solid #8886;border-radius:12px;padding:12px;margin:8px 0}
</style></head><body><h1>Акції 1+1 і 2+2</h1><p>Оновлено: @DATE@. @STATUS@</p>
<input id="q" placeholder="Пошук товару">
<select id="s"><option value="">Усі магазини</option>@OPTIONS@</select>
@CARDS@
<script>
function f(){for(const a of document.querySelectorAll('article'))
a.hidden=!(a.textContent.toLowerCase().includes(q.value.toLowerCase())&&(!s.value||a.dataset.s===s.value))}
q.oninput=f;s.onchange=f;
</script></body></html>"""


def main():
    rows, counts = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="pl-PL", viewport={"width": 1366, "height": 900})
        for store, urls in STORES.items():
            found = scrape(page, store, urls)
            counts.append(f"{store}: {len(found)}")
            rows += found
        browser.close()

    e = html.escape
    cards = "".join(
        f'<article data-s="{e(r["store"])}"><b>{e(r["deal"])} · {e(r["store"].title())}</b>'
        f'<p>{e(r["description"])}</p>'
        + (f'<a href="{e(r["link"])}">Відкрити</a>' if r["link"].startswith("http") else "")
        + "</article>"
        for r in rows)
    options = "".join(f'<option value="{s}">{s.title()}</option>' for s in STORES)
    out = (PAGE.replace("@DATE@", date.today().isoformat())
           .replace("@STATUS@", "Знайдено: " + ", ".join(counts))
           .replace("@OPTIONS@", options)
           .replace("@CARDS@", cards or "<p>Акцій не знайдено.</p>"))
    Path("site").mkdir(exist_ok=True)
    Path("site/index.html").write_text(out, encoding="utf-8")


if __name__ == "__main__":
    main()

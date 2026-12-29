"""Збирає акції та створює мобільну сторінку site/index.html."""
import html
import json
import re
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

from gemini_gazetka import gazetka_rows
from promocje import STORES, scrape
from watch import alpro_rows

PAGE = """<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Акції в магазинах</title><style>
:root{color-scheme:light dark;--bg:#f3f4f6;--card:#fff;--fg:#111;--mute:#666}
@media(prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#1b1e25;--fg:#f2f2f2;--mute:#9aa}}
body{font-family:system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:0 auto;max-width:600px;padding:14px;overflow-wrap:anywhere}
h1{margin:4px 0}small{color:var(--mute)}
input{font-size:16px;width:100%;box-sizing:border-box;padding:12px;border-radius:12px;border:1px solid #8886;margin:10px 0}
nav{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
button{font-size:15px;padding:8px 12px;border-radius:20px;border:2px solid transparent;background:var(--card);color:var(--fg)}
button.on{border-color:#3b82f6}
article{background:var(--card);border-radius:16px;padding:14px;margin:10px 0}
.badge{display:inline-block;padding:4px 10px;border-radius:8px;font-weight:700;margin-right:6px}
.biedronka{background:#c8102e;color:#fff}.lidl{background:#0050aa;color:#fff}
.aldi{background:#0b1f5c;color:#fff}.rossmann{background:#a50034;color:#fff}
.deal{background:#ffd60a;color:#111}
h3{margin:10px 0 4px;font-size:18px}.price{font-size:24px;font-weight:800}
details{margin-top:8px;color:var(--mute)}a{color:#3b82f6}
</style></head><body><h1>🛒 Акції тижня</h1><small>Оновлено: @DATE@</small>
<input id="q" placeholder="🔍 Пошук товару (польською)">
<nav data-k="s">@STORES@</nav><nav data-k="d">@DEALS@</nav>
<p id="n"></p>@CARDS@
<script>
const sel={s:'',d:''};
function f(){let c=0;for(const a of document.querySelectorAll('article')){
a.hidden=!(a.textContent.toLowerCase().includes(q.value.toLowerCase())&&(!sel.s||a.dataset.s===sel.s)&&(!sel.d||a.dataset.d===sel.d));
if(!a.hidden)c++}n.textContent=c?'Показано: '+c:'0'}
for(const b of document.querySelectorAll('button'))b.onclick=()=>{const k=b.parentElement.dataset.k;
sel[k]=b.dataset.v;for(const x of b.parentElement.children)x.classList.toggle('on',x===b);f()};
q.oninput=f;f();
</script></body></html>"""

DEALS = ["1+1", "2+2", "2-й за 1 zł", "⭐ Alpro"]
SKIP = re.compile(r"gratis|cena|aktywuj|za 1\s*zł|^[\d.,]+\s*(zł)?$|sklepach", re.I)


def details(text):
    """Витягує з опису назву, ціну та дати."""
    parts = [p.strip() for p in text.split("|") if p.strip()]
    good = [p for p in parts if not SKIP.search(p)] or parts or ["Товар"]
    short = next((m.group(1) for p in parts
                  if (m := re.match(r"(.+?) dla [\d.,]+ PLN", p))), None)
    name = short or good[0]
    if not short and len(name) < 20 and len(good) > 1:
        name += " " + good[1]
    price = next((m.group(1) for p in parts
                  if (m := re.match(r"(\d+[.,]\d{2})\s*(?:zł)?$", p))), "")
    dates = re.search(r"\d{1,2}(?:\.\d{2}\.?)?\s*-\s*\d{1,2}\.\d{2}(?:\.\d{4})?", text)
    return name[:90], price, dates.group(0) if dates else ""


def card(r):
    e = html.escape
    name, price, dates = ((r["name"], r["price"], r["dates"]) if "name" in r
                          else details(r["description"]))
    out = (f'<article data-s="{r["store"]}" data-d="{e(r["deal"])}">'
           f'<span class="badge {r["store"]}">{r["store"].title()}</span>'
           f'<span class="badge deal">{e(r["deal"])}</span><h3>{e(name)}</h3>')
    if price:
        out += f'<div class="price">{e(price)} zł</div>'
    if dates:
        out += f"<div>📅 {e(dates)}</div>"
    if "kupon" in r["description"].lower() or "картка" in r["description"]:
        out += "<div>📱 Потрібна картка або купон у застосунку</div>"
    out += f'<details><summary>Умови</summary>{e(r["description"])}</details>'
    if r["link"].startswith("http"):
        out += f'<a href="{e(r["link"])}">Відкрити на сайті →</a>'
    return out + "</article>"


def chips(values, rows, key):
    total = f'<button class="on" data-v="">Усі ({len(rows)})</button>'
    return total + "".join(
        f'<button data-v="{v}">{v.title() if key == "store" else v} ({sum(r[key] == v for r in rows)})</button>'
        for v in values)


def wanted(r):
    """У пункті Alpro лишає тільки Alpro Barista Kokos."""
    if r["deal"] != "⭐ Alpro":
        return True
    name = r["name"].lower()
    if "alpro" not in name:
        return False
    if "kokos" in name:
        info = r["description"]  # картки з сайтів: перевіряємо ще й "barista"
        return info.startswith("Прочитано") or "barista" in (name + info).lower()
    # акція на всі напої Alpro також стосується цього товару
    return bool(re.search(r"wszystk|alpro barista$", name)) and not re.search(
        r"owsian|migda|soj|ryż|jogurt|deser", name)


def render(rows):
    rows = [r for r in rows if wanted(r)]
    return (PAGE.replace("@DATE@", date.today().strftime("%d.%m.%Y"))
            .replace("@STORES@", chips(STORES, rows, "store"))
            .replace("@DEALS@", chips(DEALS, rows, "deal"))
            .replace("@CARDS@", "".join(map(card, rows))))


def main():
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale="pl-PL", viewport={"width": 1366, "height": 900})
        for store, urls in STORES.items():
            rows += scrape(page, store, urls)
        rows += alpro_rows(browser)
        auto = gazetka_rows(browser)
        browser.close()
    manual = Path("gazetka.json")  # запасний список, виписаний вручну
    if len(auto) < 10 and manual.exists():  # ШІ прочитав замало
        auto += json.loads(manual.read_text(encoding="utf-8"))
    today = date.today().isoformat()  # минулі акції не показуємо
    rows += [r for r in auto if r["end"] >= today]
    Path("site").mkdir(exist_ok=True)
    Path("site/index.html").write_text(render(rows), encoding="utf-8")


if __name__ == "__main__":
    main()

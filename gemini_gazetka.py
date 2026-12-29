"""Відкриває газетки Biedronka і читає їхні сторінки через Gemini API."""
import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.request
from pathlib import Path

from PIL import Image

LIST_URL = "https://www.biedronka.pl/pl/gazetki"
WANTED = re.compile(r"codziennie-niskie-ceny|hity|festiwal", re.I)
API = "https://generativelanguage.googleapis.com/v1beta/"
PROMPT = """Це сторінки польської газетки Biedronka. Випиши ЛИШЕ акції типів:
"1+1" (gratis), "2+2" (gratis), "2-й за 1 zł" (drugi za 1 zł).
Не включай 2+1 та знижки у відсотках. Нічого не вигадуй.
Виняток: БУДЬ-ЯКУ акцію на Alpro Barista Kokos (також на всі напої Alpro
чи Alpro Barista) додай з deal "⭐ Alpro".
Відповідь: JSON-масив об'єктів з полями deal, name (товар польською),
price (ціна без акції, наприклад "15,99", або ""), dates (як на сторінці),
end (останній день акції, РРРР-ММ-ДД, поточний рік 2026/2027),
card (true, якщо потрібна картка Moja Biedronka),
img (номер зображення, на якому ця акція). Якщо акцій немає: []."""


def api(path, body=None):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body else None,
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as res:
        return json.load(res)


def pick_models():
    """Найновіша Flash і запасна Flash-Lite, доступні для цього ключа."""
    found = {"": [], "-lite": []}
    for m in api("models?pageSize=1000")["models"]:
        match = re.fullmatch(r"models/gemini-([\d.]+)-flash(-lite)?", m["name"])
        if match and "generateContent" in m.get("supportedGenerationMethods", []):
            found[match.group(2) or ""].append((float(match.group(1)), m["name"]))
    return [max(v)[1] for v in found.values() if v]


def load_cache():
    """Прочитане минулого разу: лежить поруч з опублікованою сторінкою."""
    try:
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/")
        url = f"https://{owner}.github.io/{repo}/cache.json"
        with urllib.request.urlopen(url, timeout=30) as res:
            return json.load(res)
    except Exception as e:
        print(f"[gazetka] кешу ще немає: {e}")
        return {}


def page_images(browser, url, limit=90):
    images = {}

    def grab(res):
        try:
            if not res.headers.get("content-type", "").startswith("image/"):
                return
            data = res.body()
            if len(data) < 40000:
                return
            img = Image.open(io.BytesIO(data)).convert("RGB")
            if img.width >= 500 and img.height > img.width:  # сторінка газетки
                img.thumbnail((1400, 1800))
                out = io.BytesIO()
                img.save(out, "JPEG", quality=80)
                images[res.url] = out.getvalue()
        except Exception:
            pass

    page = browser.new_page(locale="pl-PL", viewport={"width": 1366, "height": 900})
    page.on("response", grab)
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)
    for label in ("Zaakceptuj", "Akceptuj"):
        try:
            page.get_by_role("button", name=re.compile(label)).first.click(timeout=2000)
            break
        except Exception:
            pass
    idle = 0
    for n in range(2, limit, 2):  # відкриваємо сторінки за номером: #page=N
        if idle >= 4 or len(images) >= limit:
            break
        before = len(images)
        try:
            page.goto("about:blank")
            page.goto(f"{url}#page={n}", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(1000)
        except Exception as e:
            print(f"    сторінка {n}: {e}")
        idle = 0 if len(images) > before else idle + 1
    page.close()
    return [(u, d) for d, u in {d: u for u, d in images.items()}.items()]  # (адреса, картинка)


def read_pages(models, pages):
    """Повертає список акцій або None, якщо жодна модель не відповіла."""
    parts = [{"text": PROMPT}]
    for n, data in enumerate(pages, 1):
        parts += [{"text": f"Зображення {n}:"},
                  {"inline_data": {"mime_type": "image/jpeg",
                                   "data": base64.b64encode(data).decode()}}]
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"}}
    for wait in (30, 90):
        for model in models:
            try:
                answer = api(f"{model}:generateContent", body)
                return json.loads(answer["candidates"][0]["content"]["parts"][-1]["text"])
            except Exception as e:
                print(f"    {model}: {e}")
        time.sleep(wait)
    return None


def add_rows(entry, found, url, page_urls):
    for r in found:
        deal, name = r.get("deal"), r.get("name")
        if deal not in ("1+1", "2+2", "2-й за 1 zł", "⭐ Alpro") or not name:
            continue
        try:  # посилання на саму сторінку з акцією
            link = page_urls[int(r["img"]) - 1] if int(r["img"]) > 0 else url
        except (KeyError, IndexError, TypeError, ValueError):
            link = url
        note = "Прочитано ШІ з газетки, перевірте перед покупкою."
        if r.get("card"):
            note += " Потрібна картка Moja Biedronka."
        entry["rows"][f"{deal}|{name.lower()}"] = {
            "store": "biedronka", "deal": deal, "name": name,
            "price": r.get("price") or "", "dates": r.get("dates") or "",
            "end": r.get("end") or "2099-01-01", "description": note, "link": link}


def gazetka_rows(browser):
    if not os.environ.get("GEMINI_API_KEY"):
        print("[gazetka] немає ключа GEMINI_API_KEY")
        return []
    old, cache, failed = load_cache(), {}, 0
    try:
        page = browser.new_page()
        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
        links = page.eval_on_selector_all("a[href*='press,id']", "a => a.map(x => x.href)")
        page.close()
        links = list(dict.fromkeys(u.split("#")[0] for u in links if WANTED.search(u)))[:3]
        print(f"[gazetka] газеток: {len(links)}")
        cache = {u: old[u] for u in links if old.get(u, {}).get("v") == 3}  # старі записи перечитуємо
        models = None
        for url in links:
            entry = cache.setdefault(url, {"v": 3, "rows": {}, "done": [], "complete": False})
            if entry["complete"]:
                print(f"[gazetka] уже прочитана: {url}")
                continue
            images = page_images(browser, url)
            new = [(hashlib.sha1(i).hexdigest(), u, i) for u, i in images]
            new = [x for x in new if x[0] not in entry["done"]]
            print(f"[gazetka] {url}: сторінок {len(images)}, нових {len(new)}")
            left = len(new)
            for n in range(0, len(new), 12):
                if failed >= 2:  # ліміт вичерпано, дочитаємо наступного разу
                    break
                models = models or pick_models()
                batch = new[n:n + 12]
                found = read_pages(models, [i for _, _, i in batch])
                if found is None:
                    failed += 1
                    continue
                failed = 0
                add_rows(entry, found, url, [u for _, u, _ in batch])
                entry["done"] += [h for h, _, _ in batch]
                left -= len(batch)
                time.sleep(15)
            entry["complete"] = bool(images) and left == 0
    except Exception as e:
        print(f"[gazetka] помилка: {e}")
        cache = cache or old
    Path("site").mkdir(exist_ok=True)
    Path("site/cache.json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    rows = [r for entry in cache.values() for r in entry["rows"].values()]
    print(f"[gazetka] знайдено акцій: {len(rows)}")
    return rows

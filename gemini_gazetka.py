"""Відкриває газетки Biedronka і читає їхні сторінки через Gemini API."""
import base64
import io
import json
import os
import re
import time
import urllib.request

from PIL import Image

LIST_URL = "https://www.biedronka.pl/pl/gazetki"
WANTED = re.compile(r"codziennie-niskie-ceny|hity|festiwal", re.I)
API = "https://generativelanguage.googleapis.com/v1beta/"
PROMPT = """Це сторінки польської газетки Biedronka. Випиши ЛИШЕ акції типів:
"1+1" (gratis), "2+2" (gratis), "2-й за 1 zł" (drugi za 1 zł).
Не включай 2+1 та знижки у відсотках. Нічого не вигадуй.
Відповідь: JSON-масив об'єктів з полями deal, name (товар польською),
price (ціна без акції, наприклад "15,99", або ""), dates (як на сторінці),
end (останній день акції, РРРР-ММ-ДД, поточний рік 2026/2027),
card (true, якщо потрібна картка Moja Biedronka). Якщо акцій немає: []."""


def api(path, body=None):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body else None,
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as res:
        return json.load(res)


def pick_model():
    """Найновіша модель Flash, доступна для цього ключа."""
    found = []
    for m in api("models?pageSize=1000")["models"]:
        match = re.fullmatch(r"models/gemini-([\d.]+)-flash", m["name"])
        if match and "generateContent" in m.get("supportedGenerationMethods", []):
            found.append((float(match.group(1)), m["name"]))
    return max(found)[1]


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
    return list(dict.fromkeys(images.values()))


def read_pages(model, pages):
    parts = [{"text": PROMPT}] + [
        {"inline_data": {"mime_type": "image/jpeg",
                         "data": base64.b64encode(p).decode()}} for p in pages]
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"}}
    for attempt in (1, 2):
        try:
            answer = api(f"{model}:generateContent", body)
            return json.loads(answer["candidates"][0]["content"]["parts"][-1]["text"])
        except Exception as e:
            print(f"    Gemini, спроба {attempt}: {e}")
            time.sleep(60)
    return []


def gazetka_rows(browser):
    if not os.environ.get("GEMINI_API_KEY"):
        print("[gazetka] немає ключа GEMINI_API_KEY")
        return []
    rows = {}
    try:
        model = pick_model()
        print(f"[gazetka] модель: {model}")
        page = browser.new_page()
        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)
        links = page.eval_on_selector_all("a[href*='press,id']", "a => a.map(x => x.href)")
        page.close()
        links = list(dict.fromkeys(u.split("#")[0] for u in links if WANTED.search(u)))[:3]
        print(f"[gazetka] газеток: {len(links)}")
        for url in links:
            images = page_images(browser, url)
            print(f"[gazetka] {url}: сторінок {len(images)}")
            for i in range(0, len(images), 12):
                for r in read_pages(model, images[i:i + 12]):
                    deal, name = r.get("deal"), r.get("name")
                    if deal not in ("1+1", "2+2", "2-й за 1 zł") or not name:
                        continue
                    note = "Прочитано ШІ з газетки, перевірте перед покупкою."
                    if r.get("card"):
                        note += " Потрібна картка Moja Biedronka."
                    rows[(deal, name.lower())] = {
                        "store": "biedronka", "deal": deal, "name": name,
                        "price": r.get("price") or "", "dates": r.get("dates") or "",
                        "end": r.get("end") or "2099-01-01",
                        "description": note, "link": url}
                time.sleep(15)  # ліміти безкоштовного тарифу
    except Exception as e:
        print(f"[gazetka] помилка: {e}")
    print(f"[gazetka] знайдено акцій: {len(rows)}")
    return list(rows.values())

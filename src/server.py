from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, request, jsonify
from readability import Document
from markdownify import markdownify as md
import requests
import json
import logging
import re
import subprocess

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("web-fetch")

app = Flask(__name__)
FETCH_POOL = ThreadPoolExecutor(max_workers=10)

CITY_ALIASES = {
    "moscow": "Moscow",
    "moskva": "Moscow",
    "москва": "Moscow",
    "spb": "Saint+Petersburg",
    "peterburg": "Saint+Petersburg",
    "питер": "Saint+Petersburg",
    "petersburg": "Saint+Petersburg",
    "saint": "Saint+Petersburg",
}


def extract_city(url):
    url_lower = url.lower()
    for key, val in CITY_ALIASES.items():
        if key in url_lower:
            return val
    m = re.search(r"weather[-/](\w+)", url_lower)
    if m:
        return m.group(1).title()
    m = re.search(r"pogoda[./](\w+)", url_lower)
    if m:
        return m.group(1).title()
    return None


def is_weather_url(url):
    patterns = [
        r"gismeteo\.", r"world-weather\.", r"sinoptik\.", r"meteoservice\.",
        r"yandex.*pogoda", r"wttr\.in", r"accuweather\.", r"weather\.com",
        r"forecast7\.", r"pogoda\.",
    ]
    return any(re.search(p, url, re.I) for p in patterns)


def parse_wttr_json(city, raw):
    data = json.loads(raw)
    cc = data.get("current_condition", [{}])[0]
    items = []
    cond = cc.get("lang_ru", [{}])[0].get("value", cc.get("weatherDesc", [{}])[0].get("value", ""))
    temp = cc.get("temp_C", "?")
    feels = cc.get("FeelsLikeC", "?")
    wind = cc.get("windspeedKmph", "?")
    humid = cc.get("humidity", "?")
    precip = cc.get("precipMM", "?")
    items.append(f"Current weather in {city}: {cond}, temperature: {temp}C (feels like {feels}C), wind: {wind} km/h, humidity: {humid}%, precipitation: {precip} mm")
    forecast = data.get("weather", [])
    if forecast:
        items.append(f"Weather forecast ({len(forecast)} days):")
        for day in forecast:
            date = day.get("date", "?")
            t_min = day.get("mintempC", "?")
            t_max = day.get("maxtempC", "?")
            hourly = day.get("hourly", [])
            day_cond = hourly[0].get("lang_ru", [{}])[0].get("value", hourly[0].get("weatherDesc", [{}])[0].get("value", "")) if hourly else ""
            day_wind = max(int(h.get("windspeedKmph", 0)) for h in hourly) if hourly else "?"
            day_precip = max(float(h.get("precipMM", 0)) for h in hourly) if hourly else 0
            items.append(f"  {date}: {t_min}..{t_max}C, {day_cond}, max wind: {day_wind} km/h, max precip: {day_precip} mm")
    content = "\n".join(items)
    log.info(f"wttr.in OK for {city}: {temp}C, {len(forecast)} days")
    return content, f"Weather in {city}"


def fetch_from_wttr_requests(city):
    try:
        resp = requests.get(f"https://wttr.in/{city}?lang=ru&format=j1", timeout=15,
                            headers={"User-Agent": "curl/8.5.0"})
        return parse_wttr_json(city, resp.text)
    except Exception as e:
        log.warning(f"wttr.in requests failed for {city}: {e}")
        return None, None


def fetch_from_wttr_curl(city):
    try:
        raw = subprocess.check_output(
            ["curl", "-s", "--max-time", "40", "--http1.0",
             f"https://wttr.in/{city}?lang=ru&format=j1"],
            timeout=60, text=True)
        return parse_wttr_json(city, raw)
    except Exception as e:
        log.warning(f"wttr.in curl JSON failed for {city}: {e}")
        return None, None


def fetch_from_wttr_text(city):
    """Fast fallback: multiple small curl calls to build weather report."""
    try:
        raw = subprocess.check_output(
            ["curl", "-s", "--max-time", "10",
             f"https://wttr.in/{city}?lang=ru&format=%C|%t|%f|%w|%h|%p"],
            timeout=15, text=True).strip()
        parts = raw.split("|")
        cond = parts[0].strip() if len(parts) > 0 else ""
        temp = parts[1].strip() if len(parts) > 1 else ""
        feels = parts[2].strip() if len(parts) > 2 else ""
        wind = parts[3].strip() if len(parts) > 3 else ""
        humid = parts[4].strip() if len(parts) > 4 else ""
        precip = parts[5].strip() if len(parts) > 5 else ""
        lines = [f"Current weather in {city}: {cond}, temperature: {temp} (feels like {feels}), wind: {wind}, humidity: {humid}, precipitation: {precip}"]
        return "\n".join(lines), f"Weather in {city}"
    except Exception as e:
        log.warning(f"wttr.in text failed for {city}: {e}")
        return None, None


def fetch_url(url, query=None):
    try:
        if is_weather_url(url):
            if query:
                q = query.lower()
                weather_kw = ["погод", "weather", "temp", "прогноз", "forecast",
                              "дожд", "rain", "снег", "snow", "ветер", "wind",
                              "гроз", "storm", "туман", "fog", "град", "hail"]
                if not any(kw in q for kw in weather_kw):
                    log.debug(f"Non-weather query '{query}', skipping wttr.in for {url}")
                else:
                    city = extract_city(url)
                    if city:
                        methods = [fetch_from_wttr_text, fetch_from_wttr_curl]
                        for method in methods:
                            content, title = method(city)
                            if content:
                                return {"url": url, "title": title,
                                        "page_content": content,
                                        "metadata": {"source": url, "via": "wttr.in"}}
            else:
                city = extract_city(url)
                if city:
                    methods = [fetch_from_wttr_text, fetch_from_wttr_curl]
                    for method in methods:
                        content, title = method(city)
                        if content:
                            return {"url": url, "title": title,
                                    "page_content": content,
                                    "metadata": {"source": url, "via": "wttr.in"}}

        resp = requests.get(
            url,
            timeout=15,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        )
        doc = Document(resp.text)
        title = doc.title()
        content = md(doc.summary(), heading_style="ATX")
        return {"url": url, "title": title, "page_content": content,
                "metadata": {"source": url, "via": "requests"}}
    except Exception as e:
        log.warning(f"HTTP fetch failed for {url}: {e}")
        return {"url": url, "title": str(e), "page_content": "",
                "metadata": {"source": url, "error": str(e), "via": "failed"}}


@app.route("/fetch")
def fetch():
    url = request.args.get("url")
    query = request.args.get("query")
    if not url:
        return jsonify({"error": "url parameter required"}), 400
    return jsonify(fetch_url(url, query))


@app.route("/fetch", methods=["POST"])
def fetch_batch():
    data = request.get_json(silent=True) or {}
    urls = data.get("urls", [])
    query = data.get("query")
    if not urls:
        return jsonify({"error": "urls required"}), 400
    future_map = {FETCH_POOL.submit(fetch_url, url, query): url for url in urls}
    results = []
    for future in as_completed(future_map):
        url = future_map[future]
        try:
            results.append(future.result())
        except Exception as e:
            results.append({"url": url, "title": str(e), "page_content": "",
                            "metadata": {"source": url, "error": str(e)}})
    return jsonify(results)


if __name__ == "__main__":
    app.run(host="localhost", port=8083)

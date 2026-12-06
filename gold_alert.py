"""Daily 24K gold rate alert for Andhra Pradesh -> WhatsApp (via CallMeBot).

Config (environment variables / GitHub Secrets):
  CALLMEBOT_PHONE   your number with country code, e.g. 919876543210
  CALLMEBOT_APIKEY  key you receive from CallMeBot
  CITY              optional, default "kakinada" (also: vijayawada, visakhapatnam, tirupati...)
  ALERT_THRESHOLD   optional, rupees per 10 g change to flag as big move (default 500)
  TARGET_PRICE      optional, alert when 24K per 10 g <= this price
  DRY_RUN=1         print the message instead of sending
"""
import json, os, re, statistics, sys, urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

CITY = os.getenv("CITY", "kakinada").lower()
THRESHOLD = float(os.getenv("ALERT_THRESHOLD", "500"))
TARGET = float(os.getenv("TARGET_PRICE", "0") or 0)
STATE_FILE = Path(__file__).with_name("last_price.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}

# Add or remove sources freely. Each returns page text; parsing is shared.
SOURCES = {
    "BankBazaar": "https://www.bankbazaar.com/gold-rate-{city}.html",
    "GoodReturns": "https://www.goodreturns.in/gold-rates/{city}.html",
    "5paisa": "https://www.5paisa.com/commodity-trading/gold/{city}",
}

NUM = r"([\d,]+(?:\.\d+)?)"
# Regexes tried in order; each captures the 24K price PER GRAM.
PATTERNS = [
    # Table layout: "24 Carat Gold Rate ... 1 gram ₹ 13,094 ₹ 13,167"
    re.compile(r"24\s*(?:carat|karat|k)\b.{0,400}?\b1\s*(?:gram|gm|g)\b\s*₹?\s*" + NUM, re.I | re.S),
    # Sentence layout: "₹14,253 per gram for 24 karat"
    re.compile(r"₹\s*" + NUM + r"\s*per\s*gram\s*for\s*24\s*(?:carat|karat|k)", re.I),
]


def to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def parse_per_gram(text: str):
    for pat in PATTERNS:
        m = pat.search(text)
        if m:
            val = float(m.group(1).replace(",", ""))
            if 5_000 <= val <= 50_000:  # sanity range for 24K INR/gram
                return val
    return None


def fetch_price():
    found = {}
    for name, url in SOURCES.items():
        try:
            r = requests.get(url.format(city=CITY), headers=HEADERS, timeout=20)
            r.raise_for_status()
            per_g = parse_per_gram(to_text(r.text))
            if per_g:
                found[name] = per_g * 10
            else:
                print(f"[warn] {name}: could not parse price", file=sys.stderr)
        except Exception as e:
            print(f"[warn] {name}: {e}", file=sys.stderr)
    if not found:
        return None, {}
    return round(statistics.median(found.values())), found


def load_last():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def build_message(price, sources, last):
    ist = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    lines = [f"🪙 *24K Gold - {CITY.title()}*", ist.strftime("%d %b %Y"),
             f"₹{price:,.0f} per 10 g  (₹{price/10:,.0f}/g)"]
    prev = last.get("price")
    if prev:
        diff = price - prev
        arrow = "🔺" if diff > 0 else "🔻" if diff < 0 else "➖"
        lines.append(f"{arrow} {diff:+,.0f} vs yesterday ({diff/prev*100:+.2f}%)")
        if abs(diff) >= THRESHOLD:
            lines.append(f"⚠️ Big move (≥ ₹{THRESHOLD:,.0f})")
    if TARGET and price <= TARGET:
        lines.append(f"🎯 At or below your target of ₹{TARGET:,.0f}!")
    if len(sources) > 1 and (max(sources.values()) - min(sources.values())) > 1500:
        lines.append("ℹ️ Sources differ noticeably; confirm with your jeweller.")
    lines.append("Excludes GST (3%) and making charges.")
    return "\n".join(lines)


def send_whatsapp(msg):
    phone, key = os.getenv("CALLMEBOT_PHONE"), os.getenv("CALLMEBOT_APIKEY")
    if not (phone and key):
        sys.exit("Set CALLMEBOT_PHONE and CALLMEBOT_APIKEY")
    url = ("https://api.callmebot.com/whatsapp.php?phone=" + urllib.parse.quote(phone)
           + "&text=" + urllib.parse.quote(msg) + "&apikey=" + urllib.parse.quote(key))
    r = requests.get(url, timeout=30)
    r.raise_for_status()


def main():
    price, sources = fetch_price()
    if price is None:
        msg = f"⚠️ Gold alert: could not fetch the {CITY.title()} rate today. Sources may have changed."
    else:
        last = load_last()
        msg = build_message(price, sources, last)
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
        # Save today's price only once per day, so re-runs still compare to yesterday
        if last.get("date") != today:
            STATE_FILE.write_text(json.dumps({"date": today, "price": price}))
    print(msg)
    if os.getenv("DRY_RUN") != "1":
        send_whatsapp(msg)


if __name__ == "__main__":
    main()

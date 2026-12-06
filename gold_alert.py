
"""
Daily 24K Gold Price Alert - Telegram Edition

Environment variables:
    TELEGRAM_BOT_TOKEN
    TELEGRAM_CHAT_ID
    CITY              Default: kakinada
    ALERT_THRESHOLD   Default: 500 INR per 10g
    TARGET_PRICE      Default: 0 (disabled)
    DRY_RUN           Default: 0
"""

import json
import logging
import os
import re
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# Configuration
IST = timezone(timedelta(hours=5, minutes=30))

CITY = os.getenv("CITY", "kakinada").lower()
THRESHOLD = float(os.getenv("ALERT_THRESHOLD", "500"))
TARGET = float(os.getenv("TARGET_PRICE", "0") or 0)
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"

STATE_FILE = Path(__file__).with_name("last_price.json")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 Chrome/124 Safari/537.36"
    )
}

SOURCES = {
    "BankBazaar": "https://www.bankbazaar.com/gold-rate-{city}.html",
    "GoodReturns": "https://www.goodreturns.in/gold-rates/{city}.html",
    "5paisa": "https://www.5paisa.com/commodity-trading/gold/{city}",
}

NUM = r"([\d,]+(?:\.\d+)?)"

PATTERNS = [
    re.compile(
        r"24\s*(?:carat|karat|k)\b.{0,400}?"
        r"\b1\s*(?:gram|gm|g)\b\s*₹?\s*" + NUM,
        re.I | re.S
    ),
    re.compile(
        r"₹\s*" + NUM +
        r"\s*per\s*gram\s*for\s*24\s*(?:carat|karat|k)",
        re.I
    ),
]


# HTTP session with retries
def create_session():
    session = requests.Session()

    retry = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"]
    )

    adapter = HTTPAdapter(max_retries=retry)

    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(HEADERS)

    return session


SESSION = create_session()


# Remove HTML tags
def to_text(html):
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


# Extract 24K price per gram
def parse_per_gram(text):
    for pattern in PATTERNS:
        match = pattern.search(text)

        if match:
            value = float(match.group(1).replace(",", ""))

            if 5000 <= value <= 50000:
                return value

    return None


# Fetch gold prices
def fetch_price():
    found = {}

    for name, url in SOURCES.items():

        try:
            response = SESSION.get(
                url.format(city=CITY),
                timeout=(10, 25)
            )

            response.raise_for_status()

            per_gram = parse_per_gram(to_text(response.text))

            if per_gram:
                found[name] = round(per_gram * 10)

                logger.info(
                    "%s: ₹%s per 10g",
                    name,
                    f"{found[name]:,}"
                )
            else:
                logger.warning(
                    "%s: Unable to parse gold price",
                    name
                )

        except requests.RequestException as error:
            logger.error("%s request failed: %s", name, error)

    if not found:
        return None, {}

    median_price = round(statistics.median(found.values()))

    return median_price, found


# Load previous price
def load_last():
    try:
        return json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return {}


# Build notification
def build_message(price, sources, last):

    now = datetime.now(IST)

    lines = [
        f"🪙 24K GOLD ALERT - {CITY.title()}",
        now.strftime("%d %b %Y %I:%M %p IST"),
        "",
        f"Current price: ₹{price:,.0f} per 10g",
        f"Per gram: ₹{price / 10:,.0f}",
    ]

    previous_price = last.get("price")

    if previous_price:
        previous_price = float(previous_price)

        difference = price - previous_price

        percentage = (
            difference / previous_price * 100
        )

        arrow = (
            "🔺" if difference > 0
            else "🔻" if difference < 0
            else "➖"
        )

        lines.extend([
            "",
            f"{arrow} Change: ₹{difference:+,.0f}",
            f"Percentage: {percentage:+.2f}%"
        ])

        if abs(difference) >= THRESHOLD:
            lines.append(
                f"⚠️ Significant movement: ₹{THRESHOLD:,.0f}"
            )

    if TARGET > 0 and price <= TARGET:
        lines.extend([
            "",
            f"🎯 Target reached!",
            f"Your target: ₹{TARGET:,.0f}"
        ])

    if len(sources) > 1:
        difference = max(sources.values()) - min(sources.values())

        if difference > 1500:
            lines.extend([
                "",
                "⚠️ Price sources differ significantly.",
                "Please verify the actual rate."
            ])

    lines.extend([
        "",
        "SOURCE PRICES:"
    ])

    for name, source_price in sources.items():
        lines.append(
            f"• {name}: ₹{source_price:,.0f}"
        )

    lines.extend([
        "",
        "Note: Indicative prices. GST and making charges may apply."
    ])

    return "\n".join(lines)


# Send Telegram notification
def send_telegram(message):

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not bot_token or not chat_id:
        raise RuntimeError(
            "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID"
        )

    url = (
        f"https://api.telegram.org/bot"
        f"{bot_token}/sendMessage"
    )

    payload = {
        "chat_id": chat_id,
        "text": message
    }

    response = SESSION.post(
        url,
        json=payload,
        timeout=(10, 25)
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram error: {result.get('description')}"
        )

    logger.info("Telegram notification sent successfully")


# Save previous price
def save_last(price):

    today = datetime.now(IST).date().isoformat()

    data = {
        "date": today,
        "price": price
    }

    STATE_FILE.write_text(
        json.dumps(data, indent=4),
        encoding="utf-8"
    )

    logger.info("Price history updated")


# Main application
def main():

    logger.info("Starting Gold Alert")
    logger.info("City: %s", CITY)

    last = load_last()

    price, sources = fetch_price()

    if price is None:

        message = (
            f"⚠️ GOLD ALERT - {CITY.title()}\n\n"
            "Unable to fetch gold prices from any source.\n"
            "Please check the source websites."
        )

        print(message)

        if not DRY_RUN:
            send_telegram(message)

        return

    message = build_message(price, sources, last)

    print(message)

    if DRY_RUN:
        logger.info("Dry run enabled. Notification not sent.")
        return

    # Send first. Update history only after successful delivery.
    send_telegram(message)

    today = datetime.now(IST).date().isoformat()

    # Preserve the first successful price saved each day.
    if last.get("date") != today:
        save_last(price)

    logger.info("Gold Alert completed successfully")


if __name__ == "__main__":

    try:
        main()

    except Exception as error:

        logger.exception("Gold Alert failed")

        if (
            not DRY_RUN
            and os.getenv("TELEGRAM_BOT_TOKEN")
            and os.getenv("TELEGRAM_CHAT_ID")
        ):
            try:
                send_telegram(
                    f"❌ Gold Alert failed:\n{type(error).__name__}: {error}"
                )
            except Exception:
                logger.exception("Failure notification could not be sent")

        sys.exit(1)

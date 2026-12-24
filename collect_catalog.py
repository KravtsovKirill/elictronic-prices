"""Collect retail snapshots and the separately published daily minimum series."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
import json
import sqlite3
from threading import Lock
import time
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from collect_prices import (
    BASE, DB, MOSCOW, USER_AGENT, create_schema, download, excluded_shop, parse_card, save_card,
)

CATALOG = BASE + "/catalog/elektronika"


def category_for(title):
    name = title.casefold()
    labels = (
        ("Смартфоны", ("iphone", "смартфон", "galaxy s", "pixel")),
        ("Ноутбуки", ("macbook", "ноутбук", "laptop")),
        ("Планшеты", ("ipad", "планшет", "galaxy tab")),
        ("Наушники", ("airpods", "наушники", "headphones")),
    )
    for category, terms in labels:
        if any(term in name for term in terms):
            return category
    return "Другая электроника"



class PublicPages:
    def __init__(self, base=BASE):
        self.robots = RobotFileParser()
        self.robots.parse(download(base + "/robots.txt").splitlines())
        self.lock = Lock()
        self.next_request = time.monotonic() + 1

    def get(self, url):
        if not self.robots.can_fetch(USER_AGENT, url):
            raise ValueError(f"robots.txt запрещает {url}")
        with self.lock:
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 1
        return download(url)


def catalog_cards(pages, limit):
    cards = {}
    catalog = CATALOG
    visited = set()
    while catalog and catalog not in visited and len(cards) < limit:
        visited.add(catalog)
        try:
            html = pages.get(catalog)
        except (OSError, ValueError) as error:
            print(f"{catalog}: {error}", flush=True)
            break
        soup = BeautifulSoup(html, "html.parser")
        for link in soup.select("a.ctl-card[href^='/p/']"):
            cards[urljoin(BASE, link["href"])] = None
        following = soup.select_one('a[rel="next"][href^="/catalog/elektronika?"]')
        catalog = urljoin(BASE, following["href"]) if following else None
    return list(cards)[:limit]


def parse_history(html, today):
    soup = BeautifulSoup(html, "html.parser")
    for island in soup.select('script[type="application/json"][data-island]'):
        payload = json.loads(island.string or "{}")
        if "series" not in payload:
            continue
        points = {}
        for point in payload["series"]:
            day = date.fromisoformat(point["day"])
            price = point["min_price"]
            shop = point["shop"]
            if day < today and type(price) is int and price > 0 and isinstance(shop, str) and shop.strip() and not excluded_shop(shop):
                points[day.isoformat()] = (price, shop.strip())
        return points
    return {}


def gather(pages, url):
    try:
        title, offers, skipped = parse_card(pages.get(url))
    except (OSError, ValueError) as error:
        return None, str(error)
    timestamp = datetime.now(MOSCOW)
    history_url = url + "?tab=history"
    try:
        points = parse_history(pages.get(history_url), timestamp.date())
    except (OSError, ValueError, KeyError, TypeError) as error:
        return (title, offers, skipped, timestamp, {}), str(error)
    return (title, offers, skipped, timestamp, points), None


def collect_catalog(target, limit):
    pages = PublicPages()
    cards = catalog_cards(pages, limit)
    successes = skipped = 0
    with closing(sqlite3.connect(target)) as db, ThreadPoolExecutor(max_workers=3) as pool:
        create_schema(db)
        db.execute("""
            CREATE TABLE IF NOT EXISTS daily_minima (
                product_id TEXT REFERENCES products(id), day TEXT NOT NULL,
                price_minor INTEGER NOT NULL CHECK(price_minor > 0), shop TEXT NOT NULL,
                source_url TEXT NOT NULL, collected_at TEXT NOT NULL,
                PRIMARY KEY (product_id, day)
            )
        """)
        futures = {url: pool.submit(gather, pages, url) for url in cards}
        for url, future in futures.items():
            result, error = future.result()
            if error:
                print(f"{url}: {error}", flush=True)
            if result is None:
                continue
            title, offers, rejected, timestamp, points = result
            product_id = url.split("/p/", 1)[1]
            with db:
                if offers or points:
                    save_card(db, url, title, offers, timestamp, category_for(title))
                db.executemany("""
                    INSERT INTO daily_minima VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(product_id, day) DO UPDATE SET
                        price_minor=excluded.price_minor, shop=excluded.shop,
                        source_url=excluded.source_url, collected_at=excluded.collected_at
                    WHERE excluded.collected_at >= daily_minima.collected_at
                """, ((product_id, day, price, shop, url + "?tab=history", timestamp.isoformat())
                      for day, (price, shop) in points.items()))
            successes += 1
            skipped += rejected
            print(f"{successes}/{len(cards)} | {len(offers)} предложений, {len(points)} минимумов | {title}",
                  flush=True)
        with db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?)",
                       (datetime.now(MOSCOW).isoformat(), len(cards), successes, skipped))
        counts = [db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                  for table in ("observations", "daily_minima")]
    print(f"Всего в базе: {counts[0]} предложений, {counts[1]} архивных минимумов")
    return successes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()
    if not 1 <= args.limit <= 200:
        parser.error("--limit: от 1 до 200")
    if not collect_catalog(DB, args.limit):
        parser.exit(1, "Не удалось получить карточки.\n")

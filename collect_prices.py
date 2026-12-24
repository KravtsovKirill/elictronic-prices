"""Collect public retail prices from Vygodin product cards into SQLite."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
import sqlite3
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from dataset import DATA

BASE = "https://vygodin.ru"
USER_AGENT = "ElectronicsPriceStudy/1.0"
MOSCOW = timezone(timedelta(hours=3))
DB = DATA / "vygodin.sqlite3"

PRODUCTS = (
    "apple-iphone-17-pro-256gb-cosmic-orange",
    "apple-iphone-17-pro-512gb-cosmic-orange",
    "apple-iphone-17-pro-max-256gb-silver",
    "smartfon-apple-iphone-17-pro-max-256-gb-kosmicheskiy-oranzhevyy-nanosim-esim-bez-rustore",
    "smartfon-apple-iphone-17-pro-max-2-tb-temno-siniy-nanosim-esim-bez-rustore",
)


def excluded_shop(value):
    key = re.sub(r"[^a-zа-я0-9]", "", value.casefold())
    return key.startswith(("kotofoto", "котофото", "xcomshop", "xcomru", "хком"))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url):
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        return response.read().decode("utf-8")


def parse_price(text):
    compact = "".join(text.split())
    if not re.fullmatch(r"[0-9]+(?:[,.][0-9]{1,2})?₽", compact):
        raise ValueError(f"Неизвестный формат цены: {text!r}")
    value = int(Decimal(compact[:-1].replace(",", ".")) * 100)
    if value <= 0:
        raise ValueError(f"Неположительная цена: {text!r}")
    return value


def parse_card(html):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.select_one("h1.pd-h1")
    rows = soup.select("table.pd-wt tbody.pd-wt-item")
    if title is None or not rows:
        raise ValueError("На странице нет заголовка или таблицы предложений")
    offers = {}
    skipped = 0
    for row in rows:
        seller = row.select_one("tr.pd-wt-main .pd-wt-name[href^='/shop/']")
        price = row.select_one("tr.pd-wt-main .pd-wt-base")
        age = row.select_one("tr.pd-wt-main .pd-wt-ago")
        availability = any(label.get_text(" ", strip=True).casefold() == "в наличии"
                           for label in row.select(".pd-rep-v b"))
        if seller is None or price is None or not availability:
            skipped += 1
            continue
        shop_id = seller["href"].rstrip("/").rsplit("/", 1)[-1]
        if excluded_shop(shop_id) or excluded_shop(seller.get_text(" ", strip=True)):
            skipped += 1
            continue
        try:
            amount = parse_price(price.get_text(" ", strip=True))
        except ValueError:
            skipped += 1
            continue
        entry = (seller.get_text(" ", strip=True), amount,
                 age.get_text(" ", strip=True) if age else "")
        if shop_id not in offers or amount < offers[shop_id][1]:
            offers[shop_id] = entry
    return title.get_text(" ", strip=True), offers, skipped


def create_schema(db):
    db.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS products (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, source_url TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sellers (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS categories (
            product_id TEXT REFERENCES products(id), name TEXT,
            PRIMARY KEY (product_id, name)
        );
        CREATE TABLE IF NOT EXISTS observations (
            product_id TEXT REFERENCES products(id), seller_id TEXT REFERENCES sellers(id),
            day TEXT NOT NULL, week TEXT NOT NULL, price_minor INTEGER CHECK(price_minor > 0),
            collected_at TEXT NOT NULL, source_age TEXT,
            PRIMARY KEY (product_id, seller_id, day)
        );
        CREATE INDEX IF NOT EXISTS vygodin_day ON observations(day, product_id);
        CREATE TABLE IF NOT EXISTS runs (
            collected_at TEXT PRIMARY KEY, requested INTEGER, collected INTEGER, skipped INTEGER
        );
    """)


def save_card(db, url, title, offers, timestamp, category="Смартфоны"):
    product = urlsplit(url).path.removeprefix("/p/")
    day = timestamp.date()
    week = day - timedelta(days=day.weekday())
    db.execute("""
        INSERT INTO products VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name, source_url=excluded.source_url
    """, (product, title, url))
    db.execute("INSERT OR IGNORE INTO categories VALUES (?, ?)", (product, category))
    for shop_id, (shop, amount, age) in offers.items():
        db.execute("""
            INSERT INTO sellers VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET name=excluded.name
        """, (shop_id, shop))
        db.execute("""
            INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_id, seller_id, day) DO UPDATE SET
                price_minor=excluded.price_minor, collected_at=excluded.collected_at,
                source_age=excluded.source_age
            WHERE excluded.collected_at >= observations.collected_at
        """, (product, shop_id, str(day), str(week), amount, timestamp.isoformat(), age))


def collect(target, slugs):
    robots = RobotFileParser()
    robots.parse(download(BASE + "/robots.txt").splitlines())
    collected, skipped, observations = 0, 0, 0
    with closing(sqlite3.connect(target)) as db:
        create_schema(db)
        for slug in slugs:
            url = urljoin(BASE, "/p/" + slug)
            if not robots.can_fetch(USER_AGENT, url):
                print(f"{url}: запрещено правилами robots.txt")
                continue
            time.sleep(1)
            try:
                html = download(url)
                timestamp = datetime.now(MOSCOW)
                title, offers, rejected = parse_card(html)
            except (OSError, ValueError) as error:
                print(f"{url}: {error}")
                continue
            with db:
                if offers:
                    save_card(db, url, title, offers, timestamp)
            collected += 1
            skipped += rejected
            observations += len(offers)
            print(f"{title} — {len(offers)} предложений")
            for shop, amount, age in offers.values():
                print(f"  {shop} — {Decimal(amount) / 100} ₽ ({age or 'время обновления не указано'})")
        with db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?, ?)",
                       (datetime.now(MOSCOW).isoformat(), len(slugs), collected, skipped))
    print(f"Карточек прочитано: {collected}/{len(slugs)}. Предложений собрано: {observations}.")
    return observations


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slugs", nargs="*", help="Идентификаторы карточек после /p/")
    args = parser.parse_args()
    slugs = tuple(dict.fromkeys(args.slugs or PRODUCTS))
    if any(not re.fullmatch(r"[a-z0-9-]+", slug) for slug in slugs):
        parser.error("Укажите только идентификаторы карточек, например apple-iphone-17-pro-256gb-cosmic-orange")
    try:
        if not collect(DB, slugs):
            parser.exit(1, "Свежих наблюдений не получено.\n")
    except OSError as error:
        parser.exit(1, f"Не удалось выполнить сбор: {error}\n")

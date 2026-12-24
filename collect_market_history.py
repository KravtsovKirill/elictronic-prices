"""Collect daily prices of new electronics from Stok public product exports."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

from bs4 import BeautifulSoup
from collect_catalog import PublicPages
from collect_prices import DB

BASE = "https://stok.io"
PREFIX = "/apple/ru/iphone/"
FAMILIES = re.compile(r"(?:[1-9][0-9]*(?:-plus|-pro|-pro-max|e)?|air)")
VARIANT = re.compile(r"(?:/20[0-9]{2})?/[0-9]+(?:gb|tb)")


def links(soup, prefix, pattern):
    return list(dict.fromkeys(
        anchor["href"] for anchor in soup.select("a[href]")
        if anchor["href"].startswith(prefix) and pattern.fullmatch(anchor["href"][len(prefix):])
    ))


EXTRA_ROOTS = (
    "/apple/ru/mac/mini/2024/m4/base/16gb",
    "/apple/ru/ipad/air/2026/m4/11",
    "/apple/ru/ipad/air/2025/m3/11",
    "/apple/ru/ipad/pro/2025/m5/11",
    "/apple/ru/ipad/mini/2024/a17/8.3",
    "/apple/ru/macbook/air/2025/m4/13/16gb",
    "/apple/ru/macbook/air/2026/m5/13/16gb",
    "/apple/ru/macbook/pro/2025/m5/14/base/16gb",
    "/apple/ru/macbook/neo/2026/a18/13/8gb",
)


def find_variants(pages, pool):
    catalog = BeautifulSoup(pages.get(BASE + PREFIX.rstrip("/")), "html.parser")
    families = links(catalog, PREFIX, FAMILIES)
    def variants_for(family):
        url = BASE + family
        try:
            soup = BeautifulSoup(pages.get(url), "html.parser")
            choices = links(soup, family, VARIANT)
            if choices:
                return choices
            years = links(soup, family, re.compile(r"/20[0-9]{2}"))
            if years:
                url = BASE + years[0]
                page = BeautifulSoup(pages.get(url), "html.parser")
                return links(page, family, VARIANT)
        except (OSError, ValueError) as error:
            print(f"{url}: {error}", flush=True)
        return []

    return list(dict.fromkeys(path for group in pool.map(variants_for, families) for path in group))


def parse_series(payload, start, end, path):
    data = json.loads(payload)
    if data["base_path"] != "/apple/ru" or data["cond"] != "sealed" or path != "/apple/ru/" + data["slug"]:

        raise ValueError("Экспорт не соответствует запрошенной конфигурации по России")
    title = data["title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Отсутствует название товара")
    result = {}
    for point in data["history"]:
        observed = date.fromisoformat(point["day"])
        if not start <= observed <= end:
            continue
        low, middle, sample = point["min"], point["median"], point["count"]
        if not all(type(value) is int for value in (low, middle, sample)):
            continue
        if low < 100 or middle < low or sample <= 0:
            continue
        result[observed.isoformat()] = ((low + 50) // 100, (middle + 50) // 100, sample)
    return title, result


def collect(target, start, end, extra_only=False):
    pages = PublicPages(BASE)
    with closing(sqlite3.connect(target)) as db, ThreadPoolExecutor(max_workers=4) as pool:
        db.execute("""
            CREATE TABLE IF NOT EXISTS market_history (
                variant TEXT NOT NULL, day TEXT NOT NULL, title TEXT NOT NULL,
                minimum_rub INTEGER NOT NULL, median_rub INTEGER NOT NULL, sample_count INTEGER NOT NULL,
                url TEXT NOT NULL, collected_at TEXT NOT NULL,
                PRIMARY KEY (variant, day)
            )
        """)
        paths = [] if extra_only else find_variants(pages, pool)
        for root in EXTRA_ROOTS:
            catalog = BeautifulSoup(pages.get(BASE + root), "html.parser")
            paths.extend(links(catalog, root, VARIANT))
        print(f"Найдено вариантов: {len(paths)}", flush=True)

        def fetch(path):
            url = BASE + path + ".json?cond=sealed"
            try:
                html = pages.get(url)
                title, rows = parse_series(html, start, end, path)
                return path, url, title, rows
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f"{url}: {error}", flush=True)
                return path, url, "", {}

        obtained = 0
        for path, url, title, rows in pool.map(fetch, paths):
            ts = datetime.now(timezone.utc).isoformat()
            with db:
                db.executemany("""
                    INSERT INTO market_history VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(variant, day) DO UPDATE SET
                        title=excluded.title, minimum_rub=excluded.minimum_rub,
                        median_rub=excluded.median_rub, sample_count=excluded.sample_count,
                        url=excluded.url, collected_at=excluded.collected_at
                    WHERE excluded.collected_at >= market_history.collected_at
                """, ((path, day, title, *values, url, ts) for day, values in rows.items()))
            obtained += len(rows)
            print(f"{path}: {len(rows)} дней", flush=True)
    return obtained


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--extra-only", action="store_true", help="Обновить планшеты и ноутбуки")
    args = parser.parse_args()
    if args.start > args.end or args.end >= date.today():
        parser.error("Укажите диапазон завершившихся дней")
    count = collect(args.database, args.start, args.end, args.extra_only)
    print(f"Загружено модель-дней: {count}")
    raise SystemExit(0 if count else 1)

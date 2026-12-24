"""Import the published rows from the S-SHOT electronics dataset previews."""
import argparse
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from collect_prices import DB, USER_AGENT, download, excluded_shop

SOURCE = "https://www.s-shot.ru/datasets/"
PLATFORMS = {
    "ozon": ("Ozon", "ozon.ru"),
    "wildberries": ("Wildberries", "wildberries.ru"),
    "yandex_market": ("Яндекс Маркет", "market.yandex.ru"),
}
REQUIRED = set("""collection_date marketplace category_id query_id query_text title
               seller_name current_price availability_status source_product_id
               source_url collected_at""".split())


def preview_offers(html):
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.select("table"):
        headers = [th.get_text(" ", strip=True) for th in table.select("thead th")]
        if not REQUIRED.issubset(headers):
            continue
        for row in table.select("tbody tr"):
            cells = row.find_all("td", recursive=False)
            values = dict(zip(headers, (cell.get_text(" ", strip=True) for cell in cells)))
            if len(cells) != len(headers) or values["category_id"] != "electronics":
                continue
            market = values["marketplace"]
            seller = values["seller_name"]
            if market not in PLATFORMS or excluded_shop(seller):
                continue
            if values["availability_status"] not in ("in_stock", "—"):
                continue
            url_cell = cells[headers.index("source_url")]
            url = url_cell.get("title") or url_cell.find("span").get_text(" ", strip=True)
            if not url.startswith("https://"):
                url = "https://" + url
            host = urlsplit(url).hostname or ""
            platform, domain = PLATFORMS[market]
            if host.removeprefix("www.") != domain:
                continue
            try:
                day = date.fromisoformat(values["collection_date"])
                observed = datetime.fromisoformat(values["collected_at"].replace("Z", "+00:00"))
                amount = int(values["current_price"])
            except ValueError:
                continue
            if observed.tzinfo is None or day != observed.date() or amount <= 0:
                continue
            yield (platform, values["source_product_id"], str(day), values["title"],
                   values["query_text"], "" if seller == "—" else seller,
                   amount, values["availability_status"], url, observed.isoformat())


def collect_marketplaces(html, target=DB):
    records = list(preview_offers(html))
    if not records:
        raise ValueError("В опубликованном превью нет подходящих предложений.")
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS marketplace_snapshots (
                platform TEXT NOT NULL, listing_id TEXT NOT NULL, day TEXT NOT NULL,
                title TEXT NOT NULL, query TEXT NOT NULL, seller TEXT,
                price_minor INTEGER NOT NULL CHECK(price_minor > 0),
                availability TEXT NOT NULL, url TEXT NOT NULL, collected_at TEXT NOT NULL,
                PRIMARY KEY (platform, listing_id, day)
            )
        """)
        db.executemany("""
            INSERT INTO marketplace_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, listing_id, day) DO UPDATE SET
                title=excluded.title, query=excluded.query, seller=excluded.seller,
                price_minor=excluded.price_minor, availability=excluded.availability,
                url=excluded.url, collected_at=excluded.collected_at
            WHERE excluded.collected_at >= marketplace_snapshots.collected_at
        """, records)
        return db.execute("SELECT count(*) FROM marketplace_snapshots").fetchone()[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="Сохранённая публичная страница превью")
    args = parser.parse_args()
    try:
        if args.html:
            html = args.html.read_text(encoding="utf-8")
        else:
            robots = RobotFileParser()
            robots.parse(download("https://www.s-shot.ru/robots.txt").splitlines())
            if not robots.can_fetch(USER_AGENT, SOURCE):
                raise ValueError("Сбор запрещён правилами robots.txt")
            html = download(SOURCE)
        print(f"Снимков маркетплейсов в базе: {collect_marketplaces(html)}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")

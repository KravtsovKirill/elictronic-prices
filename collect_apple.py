"""Refresh the complete model catalogue and Russian new-device price snapshots."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo
from xml.etree import ElementTree

from bs4 import BeautifulSoup
from collect_catalog import PublicPages
from dataset import DATA, write_json

BASE = "https://stok.io"
PREFIX = BASE + "/apple/products/"


def collect():
    pages = PublicPages(BASE)
    sitemap = ElementTree.fromstring(pages.get(BASE + "/sitemap-products.xml"))
    urls = sorted({item.text for item in sitemap.findall(".//{*}loc")
                   if item.text.startswith(PREFIX) and re.match(r"[^/]+/\d{4}/", item.text[len(PREFIX):])})
    if not urls:
        raise ValueError("Карта сайта не содержит моделей Apple")

    def read(url):
        soup = BeautifulSoup(pages.get(url), "html.parser")
        title = soup.find("h1").get_text(" ", strip=True)
        price = None
        for label in soup.select(".c"):
            if label.get_text(" ", strip=True).casefold() == "обычно за новое · вся россия":
                amount = label.find_next_sibling("b")
                digits = re.sub(r"\D", "", amount.get_text()) if amount else ""
                price = int(digits) if digits else None
                break
        return dict(title=title, family=url[len(PREFIX):].split("/")[0], url=url,
                    price=price, observed_at=datetime.now(ZoneInfo("Europe/Moscow")).isoformat())

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(read, urls))
    write_json(DATA / "apple.json", rows)
    print(len(rows), "моделей,", sum(r["price"] is not None for r in rows), "цен")


if __name__ == "__main__":
    collect()

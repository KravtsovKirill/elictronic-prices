"""Publish the collected Russian observations as one versioned JSON dataset."""

import argparse
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

DATA = Path(__file__).resolve().parent / "data"
SNAPSHOT = DATA / "dataset.json"
SCHEMA_VERSION = 1

SOURCES = (
    ("market_daily", "Stok", "market_history", """
        SELECT variant, day, title, minimum_rub, median_rub, sample_count, url, collected_at
        FROM market_history ORDER BY variant, day
    """),
    ("store_offer", "Выгодин", "observations", """
        SELECT o.product_id, p.name AS title, o.day, s.name AS seller,
               (o.price_minor + 50) / 100 AS price, p.source_url AS url,
               o.collected_at, o.source_age
        FROM observations o JOIN products p ON p.id=o.product_id
        JOIN sellers s ON s.id=o.seller_id
        ORDER BY o.day, o.product_id, o.seller_id
    """),
    ("daily_minimum", "Выгодин", "daily_minima", """
        SELECT d.product_id, p.name AS title, d.day, d.shop AS seller,
               (d.price_minor + 50) / 100 AS price, d.source_url AS url, d.collected_at
        FROM daily_minima d JOIN products p ON p.id=d.product_id ORDER BY d.day, d.product_id
    """),
    ("marketplace_offer", "S-SHOT", "marketplace_snapshots", """
        SELECT platform, listing_id, day, title, query, seller,
               (price_minor + 50) / 100 AS price, availability, url, collected_at
        FROM marketplace_snapshots ORDER BY day, platform, listing_id
    """),
)


def write_json(path, payload):
    """Replace the previous snapshot only after the new JSON is ready."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(payload, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def publish(db_path, path):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        records = [
            {"kind": kind, "source": source, **dict(row)}
            for kind, source, table, query in SOURCES if table in tables
            for row in db.execute(query)
        ]
    catalog = db_path.parent / "apple.json"
    if catalog.exists():
        for row in json.loads(catalog.read_text(encoding="utf-8")):
            records.append({"kind": "market_reference", "source": "Stok", **row,
                            "listing_id": row["url"], "day": row["observed_at"][:10]})
    write_json(path, {"schema_version": SCHEMA_VERSION, "currency": "RUB", "records": records})
    return len(records)


def revision(path):
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=3)
def read_snapshot(path, _revision):
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != SCHEMA_VERSION or payload.get("currency") != "RUB":
        raise ValueError("Неподдерживаемая версия датасета")
    records = payload["records"]
    if not isinstance(records, list):
        raise ValueError("В JSON отсутствует массив наблюдений")
    return records


def observations(path=SNAPSHOT):
    return read_snapshot(path, revision(path))


def product_group(variant):
    family = variant.removeprefix("/apple/ru/").split("/")[0]
    return {"iphone": "Смартфоны", "ipad": "Планшеты", "macbook": "Ноутбуки", "mac": "Настольные компьютеры"}.get(family, "Другие товары")


def market_rows(path=SNAPSHOT):
    return sorted((row for row in observations(path) if row["kind"] == "market_daily"),
                  key=lambda row: (row["variant"], row["day"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATA / "vygodin.sqlite3")
    parser.add_argument("--output", type=Path, default=SNAPSHOT)
    args = parser.parse_args()
    print(f"Записей в {args.output.name}: {publish(args.db, args.output)}")

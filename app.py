"""Local electronics price explorer."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlsplit

from dataset import SNAPSHOT, observations, product_group
from forecast import HORIZONS, forecasts, retail_forecast

STATIC = SNAPSHOT.parent.parent / "static"
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


# S-SHOT groups each listing by the search query used to collect it.
DEVICE_QUERIES = {"смартфон", "смартфоны", "ноутбук", "ноутбуки", "планшет", "планшеты",
                  "телевизор", "телевизоры", "монитор", "мониторы"}


def query(path, params):
    if path == "/api/apple":
        return json.loads((SNAPSHOT.parent / "apple.json").read_text(encoding="utf-8"))
    rows = observations()
    if path == "/api/offers":
        return [r for r in rows if r["kind"] in {"store_offer", "market_reference"} or
                (r["kind"] == "marketplace_offer" and r["query"].strip().casefold() in DEVICE_QUERIES)]
    if path == "/api/minima":
        return [r for r in rows if r["kind"] == "daily_minimum" and r["product_id"] == params.get("product")]
    if path == "/api/product":
        listing = params.get("listing")
        if listing:
            item = next((r for r in rows if r["kind"] == "market_reference" and r["listing_id"] == listing), None)
            if item is None:
                return None
            family, year, *parts = urlsplit(item["url"]).path.split("/products/")[1].strip("/").split("/")
            line = "mac/imac" if family == "imac" else family.replace("-", "/")
            parts = [{"a17-pro": "a17", "a18-pro": "a18"}.get(p, p) for p in parts]
            prefix = "/apple/ru/" + "/".join([line] + ([] if family == "iphone" else [year]) + parts) + "/"
            minima = {}
            for row in rows:
                if (row["kind"] == "market_daily" and row["variant"].startswith(prefix)
                        and row["day"] <= item["day"] and row["minimum_rub"] > 0):
                    day = row["day"]
                    minima[day] = min(minima.get(day, row["minimum_rub"]), row["minimum_rub"])
            history = [{"day": day, "price": price, "seller": "—"} for day, price in sorted(minima.items())]
            return {"history": history, "predictions": retail_forecast(history)}
        history = sorted((r for r in rows if r["kind"] == "daily_minimum"
                          and r["product_id"] == params.get("product")
                          and r["day"] <= params.get("day", "9999-12-31")), key=lambda r: r["day"])
        return {"history": history, "predictions": retail_forecast(history)}
    if path == "/api/variants":
        variants = {r["variant"]: r["title"] for r in rows if r["kind"] == "market_daily"}
        items = []
        for key, title in variants.items():
            horizons = {r["horizon"] for r in forecasts(SNAPSHOT, key) if r["point"]}
            if set(HORIZONS).issubset(horizons):
                model, separator, storage = title.rpartition(" · ")
                items.append({"id": key, "group": product_group(key),
                              "model": model.replace(" · ", " ") if separator else title,
                              "storage": storage if separator else "Стандартная"})
        return sorted(items, key=lambda item: (item["model"], item["id"]))
    if path == "/api/forecast":
        variant = params.get("variant", "")
        history = sorted((r for r in rows if r["kind"] == "market_daily" and r["variant"] == variant),
                         key=lambda r: r["day"])
        if history:
            return {"history": history, "predictions": forecasts(SNAPSHOT, variant)}
    return None


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ASSETS:
            name, mime = ASSETS[url.path]
            body = (STATIC / name).read_bytes()
        else:
            result = query(url.path, {k: v[0] for k, v in parse_qs(url.query).items()})
            if result is None:
                return self.send_error(404)
            body = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
            mime = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not SNAPSHOT.exists():
        parser.error("Сначала выполните python dataset.py")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"http://127.0.0.1:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

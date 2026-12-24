"""Inventory public HTML controls and local destinations without submitting forms."""
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qs
import csv
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "Frontend Web"


def classify(page, tag):
    href = tag.get("href", tag.get("action", "")).strip()
    url = urlsplit(href)
    if url.scheme == "javascript" or href == "#":
        return "placeholder"
    if url.scheme or url.netloc:
        return "external"
    if parse_qs(url.query).get("demo") == ["1"]:
        return "demo"
    if not href:
        return "verify handler"
    if url.path:
        path = unquote(url.path)
        if path.startswith("/") and not path.startswith("/web/"):
            return "server route"
        dest = (SITE / path[5:] if path.startswith("/web/") else page.parent / path).resolve()
        if not dest.is_relative_to(SITE) or not dest.exists():
            return "missing"
    return "verify navigation"


def inventory():
    for page in sorted(SITE.rglob("*.html")):
        doc = BeautifulSoup(page.read_bytes(), "html.parser", from_encoding="utf-8")
        for i, tag in enumerate(doc.select("a,button,form,input,select,textarea,[role=button],summary,[onclick]"), 1):
            label = tag.get("aria-label") or tag.get("title") or tag.get("name") or tag.get_text(" ", strip=True)
            yield (str(page.relative_to(SITE)), i, tag.name, tag.get("id", ""),
                   " ".join(label.split())[:80], tag.get("href", tag.get("action", "")), classify(page, tag))


if __name__ == "__main__":
    rows = list(inventory())
    output = ROOT / "docs/production/controls.csv"
    with output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("page", "ordinal", "element", "id", "label", "target", "review"))
        writer.writerows(rows)
    print(len(list(SITE.rglob("*.html"))), "pages", len(rows), "controls", Counter(row[-1] for row in rows))

"""Scrape every Bellhaven community from the public website (read-only).

python scraper.py   prints what the site lists, which is handy for a quick check.
"""
import re
import time

import requests
from bs4 import BeautifulSoup

import config


def fetch(session, path):
    response = session.get(config.SITE_URL + path, timeout=30)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def community_links(soup):
    """Every link to a community detail page (/communities/<slug>) on this page."""
    return [a["href"] for a in soup.select('a[href^="/communities/"]')]


def find_all_communities(session):
    """Detail-page paths from the homepage plus every directory page.

    Two traps on this site:
      - asking for a page past the end (?page=4) quietly repeats the last page, so we follow
        the "Next" link instead of counting pages, and stop if a page comes round again;
      - one community is linked only from the homepage's "new this year" notice, so the
        directory alone would miss it.
    """
    paths = community_links(fetch(session, "/"))
    page, visited = "/communities", set()
    while page and page not in visited:
        visited.add(page)
        soup = fetch(session, page)
        paths += community_links(soup)
        next_link = soup.find("a", string=re.compile("Next"))
        page = next_link["href"] if next_link else None
    return list(dict.fromkeys(paths))  # drop repeats, keep first-seen order


def parse_community(soup, path):
    """One detail page -> a location dict."""
    labels = [dt.get_text(strip=True) for dt in soup.select("dl.detail dt")]
    fields = dict(zip(labels, soup.select("dl.detail dd")))

    # Address is "street<br>City, ST 12345"; the last line is city/state/zip.
    lines = [line.strip() for line in fields["Address"].get_text("\n").splitlines() if line.strip()]
    match = re.match(r"(.+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$", lines[-1])
    if not match:  # fail loudly rather than store a half-read address
        raise ValueError(f"Can't read the address on {path}: {lines}")
    city, state, zip_code = match.groups()

    def text(label):
        return fields[label].get_text(strip=True) if label in fields else ""

    offerings = fields["Care Offerings"].select(".badge") if "Care Offerings" in fields else []
    return {
        "slug": path.rstrip("/").rsplit("/", 1)[-1],
        "url": config.SITE_URL + path,
        "name": soup.select_one("h1").get_text(strip=True),
        "street": ", ".join(lines[:-1]),
        "city": city.strip(),
        "state": state,
        "zip": zip_code,
        "care_offerings": [badge.get_text(strip=True) for badge in offerings],
        "administrator": text("Administrator"),
        "phone": text("Phone"),
    }


def scrape_locations():
    """All communities on the website, as a list of dicts."""
    session = requests.Session()
    session.headers["User-Agent"] = "bellhaven-crm-sync (take-home exercise)"
    locations = []
    for path in find_all_communities(session):
        locations.append(parse_community(fetch(session, path), path))
        time.sleep(0.1)  # be polite to the site
    return locations


if __name__ == "__main__":
    found = scrape_locations()
    for loc in found:
        print(f"{loc['name']:50} {loc['street']}, {loc['city']}, {loc['state']} {loc['zip']}"
              f" | {', '.join(loc['care_offerings'])}")
    print(f"{len(found)} communities")

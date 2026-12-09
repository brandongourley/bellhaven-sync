from bs4 import BeautifulSoup

import scraper


def soup(html):
    return BeautifulSoup(html, "html.parser")


def test_follows_next_links_and_reads_the_homepage(monkeypatch):
    pages = {
        "/": '<a href="/communities/findlay">New this year: Findlay</a><a href="/communities">All</a>',
        "/communities": '<a href="/communities/akron">Akron</a><a href="/communities?page=2">Next &rarr;</a>',
        # The last page links to itself as "Next", like a site that repeats its last page.
        "/communities?page=2": '<a href="/communities/erie">Erie</a><a href="/communities/akron">Akron</a>'
                               '<a href="/communities?page=2">Next &rarr;</a>',
    }
    monkeypatch.setattr(scraper, "fetch", lambda session, path: soup(pages[path]))
    assert scraper.find_all_communities(None) == ["/communities/findlay", "/communities/akron", "/communities/erie"]


def test_parse_community_reads_every_field():
    html = """<h1>Bellhaven of Tiffin</h1>
    <dl class="detail">
      <dt>Address</dt><dd>45 St Lawrence Dr<br>Suite 2<br>Tiffin, OH 44883</dd>
      <dt>Care Offerings</dt><dd><span class="badge">Short-Term Rehabilitation &amp; Nursing</span>
                                 <span class="badge">Assisted Living</span></dd>
      <dt>Administrator</dt><dd>Dana Reyes</dd>
      <dt>Phone</dt><dd>(419) 555-0144</dd>
    </dl>"""
    loc = scraper.parse_community(soup(html), "/communities/bellhaven-of-tiffin")
    assert loc["slug"] == "bellhaven-of-tiffin"
    assert loc["name"] == "Bellhaven of Tiffin"
    assert loc["street"] == "45 St Lawrence Dr, Suite 2"
    assert (loc["city"], loc["state"], loc["zip"]) == ("Tiffin", "OH", "44883")
    assert loc["care_offerings"] == ["Short-Term Rehabilitation & Nursing", "Assisted Living"]
    assert (loc["administrator"], loc["phone"]) == ("Dana Reyes", "(419) 555-0144")


def test_an_unreadable_address_stops_the_run():
    html = '<h1>X</h1><dl class="detail"><dt>Address</dt><dd>Somewhere in Ohio</dd></dl>'
    try:
        scraper.parse_community(soup(html), "/communities/x")
    except ValueError as error:
        assert "/communities/x" in str(error)
    else:
        raise AssertionError("expected a ValueError")

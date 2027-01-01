"""docs/ is https://mucbits.ca: every link inside it leads to a file that is there."""
import html.parser
import pathlib
import unittest
import urllib.parse

DOCS = pathlib.Path(__file__).resolve().parent.parent / "docs"


class Page(html.parser.HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.links, self.ids = [], set()
        self.feed(path.read_text())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.links += [a[k] for k in ("href", "src") if a.get(k)]
        if a.get("id"):
            self.ids.add(a["id"])


class Site(unittest.TestCase):
    def test_links_lead_somewhere(self):
        pages = {p: Page(p) for p in DOCS.rglob("*.html")}
        for path, page in pages.items():
            for link in page.links:
                u = urllib.parse.urlsplit(link)
                if u.scheme or u.netloc:
                    continue
                # a leading slash means the top of the site (404.html is shown at any depth)
                base = DOCS if u.path.startswith("/") else path.parent
                target = (base / urllib.parse.unquote(u.path).lstrip("/")).resolve() if u.path else path
                if target.is_dir():
                    target /= "index.html"
                with self.subTest(page=str(path.relative_to(DOCS)), link=link):
                    self.assertTrue(target.is_file())
                    if u.fragment and target in pages:
                        self.assertIn(u.fragment, pages[target].ids)

    def test_shared_links_have_a_picture(self):
        self.assertTrue((DOCS / "assets" / "share.png").is_file())
        for path in [*DOCS.glob("*.html"), *DOCS.glob("muc*/*.html")]:
            if path.name != "404.html":
                with self.subTest(page=str(path.relative_to(DOCS))):
                    self.assertIn('<meta property="og:image" content="https://mucbits.ca/assets/share.png">', path.read_text())


if __name__ == "__main__":
    unittest.main()

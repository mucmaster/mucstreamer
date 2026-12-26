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
                target = (path.parent / urllib.parse.unquote(u.path)).resolve() if u.path else path
                if target.is_dir():
                    target /= "index.html"
                with self.subTest(page=str(path.relative_to(DOCS)), link=link):
                    self.assertTrue(target.is_file())
                    if u.fragment and target in pages:
                        self.assertIn(u.fragment, pages[target].ids)


if __name__ == "__main__":
    unittest.main()

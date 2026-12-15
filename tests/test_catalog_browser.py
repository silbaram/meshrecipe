"""Offline HTML tests, including untrusted repository metadata."""
from base64 import b64encode
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "meshrecipe" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import catalog_browser as browser


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.tags = []
        self.data = []
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, content):
        self.data.append(content)

    def elements(self, name):
        return [attrs for tag, attrs in self.tags if tag == name]


class TestBrowser(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "catalog" / "index.html"
        self.row = dict(id="wheel-v001", title="휠", description="림과 허브", category="wheel",
                        source="demo", key="demo:wheel-v001", tags=["전륜", "바퀴"], parts=["림", "허브"],
                        kind="part", status="published", revision="a" * 40, preview_path=None,
                        parameters={"width": {"min": 250, "default": 300, "max": 350}})

    def write(self, *rows):
        browser.write_page(self.out, list(rows))
        return Page(self.out)

    def test_pinned_command_and_search_fields(self):
        page = self.write(self.row)
        self.assertEqual(page.elements("img"), [])
        self.assertIn("전륜", page.elements("article")[0]["data-query"])
        self.assertIn("허브", page.elements("article")[0]["data-query"])
        self.assertIn("250 ~ 350", page.data)
        self.assertIn("300", page.data)
        self.assertIn("python scripts/catalog.py fetch demo:wheel-v001 --preview-only --revision " + "a"*40,
                      page.data)
        self.assertEqual([x["data-field"] for x in page.elements("select")], ["source", "status", "category"])

    def test_local_previews_escape_special_names(self):
        image = self.root / "a #100%.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n")
        published = dict(self.row, preview_path=str(image))
        local = dict(published, source="local", key="local:wheel-v001", status="accepted", kind="model")
        page = self.write(published, local)
        self.assertEqual(len(page.elements("img")), 2)
        for attr, name in (("src", "img"), ("href", "a")):
            self.assertEqual(page.elements(name)[0][attr], "../a%20%23100%25.png")
        self.assertNotIn("--preview-only", "".join(page.data))
        self.assertIn("python scripts/catalog.py fetch demo:wheel-v001 --revision " + "a"*40, page.data)
        self.assertNotIn("fetch local:", "".join(page.data))
        page = self.write()
        self.assertFalse(page.elements("article"))
        self.assertIn("등록된 항목이 없습니다.", page.data)

    def test_repository_metadata_cannot_inject_markup_or_remote_images(self):
        bad = '"><script>alert(1)</script><img src=x onerror="alert(2)">'
        row = dict(self.row, title=bad, category=bad, tags=[bad], description=bad,
                   parts=[bad], parameters={bad: dict(default=bad)}, source=bad, key=bad, revision=bad)
        page = self.write(*(dict(row, preview_path=p) for p in (
            "https://example.test/img.png", "//host/a.png", r"\\host\share\a.png",
            "javascript:alert(3)", "data:image/png;base64,xxx", str(self.root / "missing.png"))))
        self.assertEqual(page.elements("img"), [])
        self.assertEqual(page.elements("a"), [])
        self.assertEqual(page.elements("script"), [{}])
        self.assertIn(bad, page.data)
        self.assertFalse(any(k.startswith("on") for _, attrs in page.tags for k in attrs))
        script = next(d for d in page.data if d == browser.SCRIPT)
        digest = b64encode(sha256(script.encode()).digest()).decode()
        csp = next(meta["content"] for meta in page.elements("meta") if "http-equiv" in meta)
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'sha256-" + digest + "'", csp)
        self.assertNotIn("innerHTML", script)
        self.assertNotIn("fetch(", script)


if __name__ == "__main__":
    unittest.main()

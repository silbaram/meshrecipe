"""Offline HTML tests, including untrusted repository metadata."""
from base64 import b64encode
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess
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

    def material(self, preview):
        return dict(id="paint-v001", key="material/paint-v001", title="도장", kind="material",
                    category="enamel", source="local", status="registered", tags=["도장"],
                    aliases="청록", models=["VEGA-06"], distribution="unknown", reference={},
                    mapping=dict(kind="tile", seams="review"),
                    maps=dict(base_color=dict(size=[8, 4], bytes=128), normal=dict(size=[4, 4], bytes=42)),
                    previews={"base_color": preview})

    def test_material_maps_and_partial_preview(self):
        image = self.root / "images" / ("b" * 64)
        image.parent.mkdir()
        image.write_bytes(b"local")
        browser.write_page(self.out, [self.material(image)], kind="material")
        page = Page(self.out)
        card, = page.elements("article")
        self.assertIn("VEGA-06", card["data-query"])
        self.assertIn("청록", card["data-query"])
        maps = json.loads(card["data-info"])["maps"]
        self.assertEqual(maps["base_color"]["url"], "../images/" + image.name)
        self.assertEqual(maps["base_color"]["size"], [8, 4])
        self.assertIsNone(maps["normal"]["url"])
        self.assertEqual({b["data-map"] for b in page.elements("button") if "data-map" in b},
                         {"base_color", "normal"})
        self.assertEqual([s["data-field"] for s in page.elements("select")], ["category"])
        self.assertIn("반복 확인 필요", page.data)
        self.assertNotIn("fetch ", "".join(page.data))

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to exercise the browser filter")
    def test_material_browser_matches_codes_word_boundaries_and_korean_compounds(self):
        cured = dict(self.material(None), title="Cured rubber", category="rubber",
                     tags=["고경도가황고무", "01", "12"], aliases="metallic metalness 금속성 메탈릭",
                     models=["VEGA-06-v001", "Rover-99", "Demo DRILL-07-v003 test"])
        red = dict(cured, title="Red rubber", tags=[], aliases="", models=[], id="paint-v002", key="material/paint-v002")
        cards = self.write(cured, red).elements("article")
        expected = {
            "VEGA-01": [], "Rover-01": [], "Rover-12": [], "Rover-9": [], "VEGA-06-v002": [],
            "VEGA-06": [0], "VEGA-06-v001 rubber": [0], "rov": [0], "Rover-99": [0],
            "가황": [0], "가황고무": [0], "cured rub": [0], "red": [1], "red rubber": [1],
            "paint-v001": [0], "material/paint-v002": [1], "rubber": [0, 1],
            "DRILL-07": [0], "Demo DRILL-07-v003 test": [0], "DRILL-07-v001": [],
            "metal": [], "금속": [], "메탈": [], "metallic": [0], "금속성": [0],
        }
        script = browser.MATERIAL_SEARCH + """
const {cards,queries} = JSON.parse(require('fs').readFileSync(0,'utf8'));
const found = {};
for(const query of queries){
  const matches = materialFilter(norm(query));
  found[query] = cards.flatMap((c,i) =>
    matches(tokens(norm(c['data-query'])),JSON.parse(c['data-ids'])) ? [i] : []);
}
process.stdout.write(JSON.stringify(found));
"""
        result = subprocess.run([shutil.which("node"), "-e", script], capture_output=True, check=True,
                                input=json.dumps(dict(cards=cards, queries=list(expected))), encoding="utf-8")
        self.assertEqual(json.loads(result.stdout), expected)

    def test_material_text_and_urls_are_not_executable(self):
        bad = '"><script>alert(1)</script><img src=x onerror="alert(2)">'
        file = self.root / "images" / "unverified.png"
        file.parent.mkdir()
        file.touch()
        row = dict(self.material(file), title=bad, tags=[bad], mapping=dict(kind="tile", note=bad))
        row["previews"]["normal"] = "https://example.test/images/" + "b"*64
        page = self.write(self.row, row)
        self.assertEqual(page.elements("script"), [{}])
        self.assertFalse(any("src" in tag for tag in page.elements("img")))
        self.assertFalse(any(k.startswith("on") for _, attrs in page.tags for k in attrs))
        info = json.loads(page.elements("article")[1]["data-info"])
        self.assertEqual(info["note"], bad)
        self.assertTrue(all(m["url"] is None for m in info["maps"].values()))
        ids = [attrs["id"] for _, attrs in page.tags if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))

    def test_mixed_catalog_starts_each_card_on_its_own_first_map(self):
        color = self.material(None)
        rough = dict(self.material(None), id="rough-v001", key="material/rough-v001",
                     maps=dict(roughness=dict(size=[4, 4], bytes=42)))
        cards = self.write(self.row, color, rough).elements("article")
        self.assertEqual([json.loads(card["data-info"])["first"] for card in cards[1:]],
                         ["base_color", "roughness"])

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

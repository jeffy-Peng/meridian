"""Offline browser regressions. Requires Playwright and system Chromium."""
import shutil
import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

PUBLIC = Path(__file__).resolve().parents[1] / "public"


@unittest.skipUnless(sync_playwright and shutil.which("chromium"), "requires Playwright and Chromium")
class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.runtime.stop)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(7000)
        self.page.route("**/*", self.serve)

    def serve(self, route):
        path = route.request.url.split("?")[0].split("/")[-1]
        if path in ("index.html", "app.js", "styles.css"):
            return route.fulfill(path=PUBLIC / path)
        if path == "overview":
            return route.fulfill(json={"companies": [], "filters": {"event_types": [], "source_policy": []}})
        if "sort=hot" in route.request.url:
            return route.fulfill(status=503)
        route.fulfill(json={"items": [{"id": 1, "title": "保留时间线", "published_at": "2026-01-01"}]})

    def test_partial_failure_and_retry(self):
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList [data-favorite-key]")
        self.assertIn("保留时间线", self.page.inner_text("#eventList"))
        self.page.evaluate("window.fetch = async () => Response.json({items: []})")
        self.page.click("#hotList button")
        self.page.wait_for_selector("#hotList .hot-empty")
        self.assertIn("保留时间线", self.page.inner_text("#eventList"))

    def test_late_failure_does_not_replace_success(self):
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList [data-favorite-key]")
        self.page.evaluate("""async () => {
          let fail;
          window.fetch = () => new Promise((resolve, reject) => { fail = reject; });
          const old = loadEvents();
          window.fetch = async () => Response.json({items: [{id: 2, title: "新结果"}]});
          await loadEvents();
          fail(new Error("old"));
          await old;
        }""")
        self.assertIn("新结果", self.page.inner_text("#eventList"))
        self.assertEqual(self.page.get_attribute("#eventList", "aria-busy"), "false")

    def test_blocked_storage_does_not_block_reading_or_claim_saved(self):
        self.page.add_init_script("""Object.defineProperty(window, "localStorage", {
            get() { throw new DOMException("blocked", "SecurityError"); }
        })""")
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList [data-favorite-key]")
        button = self.page.locator("#eventList [data-favorite-key]")
        button.click()
        self.assertEqual(button.get_attribute("aria-pressed"), "false")
        self.assertIn("收藏", self.page.inner_text("#favoriteNotice"))

    def test_full_favorites_never_evicts_silently(self):
        self.page.add_init_script("""localStorage.setItem('meridian-favorites-v1', JSON.stringify(
            Array.from({length: 200}, (_, i) => ({favorite_key: 'saved' + i}))))""")
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList [data-favorite-key]")
        self.page.click("#eventList [data-favorite-key]")
        self.assertEqual(self.page.evaluate("JSON.parse(localStorage.getItem(FAVORITES_KEY)).at(-1).favorite_key"),
                         "saved199")

    def test_sort_preserves_other_days_and_uncertainty_follows_favorite(self):
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList [data-favorite-key]")
        self.page.evaluate("""() => {
          const item = {id: 42, title: "待确认", summary: "待确认", is_selected: 1,
            published_at: "2026-01-01", published_precision: "date", decision_state: "important_unverified"};
          renderHotTopics([item]);
          renderEvents([item, {id: 43, title: "昨天", published_at: "2025-12-31"}]);
          document.querySelectorAll("details.day-group")[1].open = false;
        }""")
        self.page.locator("[data-day-sort]").first.click()
        self.assertEqual(self.page.locator("details.day-group[open]").count(), 1)
        self.assertEqual(self.page.locator("#eventList .summary").count(), 0)
        self.assertIn("仅日期", self.page.inner_text("#eventList"))
        self.assertIn("待核实", self.page.inner_text("#hotList"))
        self.page.click("#hotList [data-favorite-key]")
        self.page.click('[data-side-tab="favorites"]')
        self.assertIn("待核实", self.page.inner_text("#favoriteList"))

    def test_tablet_headlines_have_readable_width(self):
        self.page.set_viewport_size({"width": 768, "height": 1024})
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#hotList button")
        self.page.evaluate("""renderHotTopics(Array.from({length: 5}, (_, id) =>
            ({id, title: "企业模型首次支持客户自管密钥", importance_score: 97})))""")
        self.assertGreater(self.page.locator(".hot-copy h3").first.bounding_box()["width"], 180)

    def test_shared_filter_link_round_trip(self):
        self.page.route("**/api/overview", lambda route: route.fulfill(json={
            "companies": [], "filters": {"event_groups": [{"id": "product","label": "产品"}],
                "event_types": [], "source_policy": [{"tier":"A","label":"官方","categories":[]}]}}))
        self.page.goto("https://example.test/index.html?mode=selected&event_group=product&source_tier=A&q=模型")
        self.page.wait_for_selector("#sourceTierFilter option[value=A]", state="attached")
        self.assertEqual(self.page.input_value("#eventTypeFilter"), "product")
        self.assertEqual(self.page.input_value("#sourceTierFilter"), "A")
        self.assertEqual(self.page.input_value("#keywordFilter"), "模型")
        self.assertEqual(self.page.get_attribute("[data-mode=selected]", "aria-pressed"), "true")
        self.page.click("#clearFiltersBtn")
        self.assertNotIn("source_tier", self.page.url)
        self.page.go_back()
        self.assertEqual(self.page.input_value("#keywordFilter"), "模型")
        self.assertEqual(self.page.input_value("#eventTypeFilter"), "product")

    def test_source_links_are_unique_and_missing_url_is_not_home(self):
        self.page.goto("https://example.test/index.html")
        self.page.wait_for_selector("#eventList h3")
        self.page.evaluate("""renderEvents([{id:1, title:'无主链接', cluster_count:3,
          evidence_sources:[{url:'https://example.org/one'}, {url:'https://example.org/one'},
                            {url:'https://example.org/two'}, {url:''}]}])""")
        self.assertEqual(self.page.locator("#eventList h3 a").count(), 0)
        self.page.click(".evidence-links summary")
        self.assertEqual(self.page.locator(".evidence-links a:visible").count(), 2)

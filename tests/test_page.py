"""Run: python -m unittest discover tests

The status page in docs/: it draws docs/chart.json, which the bot writes on
every run with botchart.save_page() and the send workflow commits to main.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "gold-price-emailer"


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class StatusPage(unittest.TestCase):
    def test_page_draws_this_repos_chart_and_last_run(self):
        page = read("docs", "index.html")
        workflow = re.search(r"workflow: '([^']+)'", page).group(1)
        self.assertTrue(os.path.exists(os.path.join(ROOT, ".github", "workflows", workflow)))
        self.assertIn(f"BotPage.mount({{repo: '{REPO}', workflow: '{workflow}'}})", page)
        self.assertIn(f"BotChart.mount(document.getElementById('history'), {{repo: '{REPO}'}})", page)
        self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", "style.css")))

    def test_send_workflow_commits_the_chart(self):
        page = read("docs", "index.html")
        workflow = re.search(r"workflow: '([^']+)'", page).group(1)
        self.assertIn("docs/chart.json", read(".github", "workflows", workflow))

    def test_bot_writes_the_chart(self):
        self.assertIn('CHART_PAGE_FILE = os.path.join("docs", "chart.json")', read("gold_price_emailer.py"))
        self.assertIn("botchart.save_page(CHART_PAGE_FILE", read("gold_price_emailer.py"))

    def test_pages_workflow_deploys_docs(self):
        wf = read(".github", "workflows", "pages.yml")
        self.assertIn("path: docs", wf)
        self.assertIn('"!docs/chart.json"', wf)


if __name__ == "__main__":
    unittest.main()

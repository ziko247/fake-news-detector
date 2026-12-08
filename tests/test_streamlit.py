import io
import json
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from streamlit.testing.v1 import AppTest


class FormTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]
        self.news_data = b'{"articles":[{"title":"Un titre","description":"Un extrait.","url":"https://example.com/test"}]}'
        self.page = AppTest.from_file(str(self.root / "frontend/streamlit_app.py"))

    def test_feed_reveals_three_at_a_time_and_resets_after_search(self):
        articles = [{"title": f"Article {index}", "url": f"https://example.com/{index}"} for index in range(7)]
        data = json.dumps({"articles": articles}).encode()
        with patch("urllib.request.urlopen", side_effect=lambda *args, **kwargs: io.BytesIO(data)) as send:
            page = self.page.run()
            def visible():
                return sum((button.key or "").startswith("news_") for button in page.button)

            self.assertEqual(visible(), 3)
            page.button(key="more_news").click().run()
            self.assertEqual(visible(), 6)
            page.button(key="more_news").click().run()
            self.assertEqual(visible(), 7)
            self.assertFalse(any(button.key == "more_news" for button in page.button))
            self.assertEqual(send.call_count, 1)
            page.button[2].click().run()
            self.assertEqual(visible(), 3)
            self.assertEqual(send.call_count, 2)

    def test_search_loads_excerpt_without_running_analysis(self):
        with patch("urllib.request.urlopen", side_effect=[io.BytesIO(self.news_data), io.BytesIO(self.news_data)]) as send:
            page = self.page.run()
            self.assertEqual(send.call_count, 1)
            self.assertTrue(send.call_args.args[0].endswith("/actualites?q="))
            self.assertEqual(page.button(key="news_0").label, "Charger l’extrait")
            page.text_input[0].set_value("transport")
            page.button[2].click().run()
            page.button(key="news_0").click().run()
        self.assertEqual(send.call_count, 2)
        self.assertTrue(send.call_args.args[0].endswith("/actualites?q=transport"))
        self.assertEqual(page.text_area[0].value, "Un titre\n\nUn extrait.")
        self.assertFalse(page.exception)

    def test_demo_loads_actual_article_without_submitting(self):
        with patch("urllib.request.urlopen", return_value=io.BytesIO(self.news_data)):
            page = self.page.run()
        with patch("urllib.request.urlopen") as send:
            page.button[0].click().run()
        send.assert_not_called()
        self.assertFalse(page.exception)
        self.assertEqual(page.text_area[0].value, (self.root / "data/demo-rgph.txt").read_text(encoding="utf-8"))
        page.selectbox[0].select("Chômage et inflation").run()
        page.button[0].click().run()
        self.assertEqual(page.text_area[0].value, (self.root / "data/demo-economie.txt").read_text(encoding="utf-8"))

    def test_submit_then_service_failure_clears_previous_result(self):
        with patch("urllib.request.urlopen", return_value=io.BytesIO(self.news_data)):
            page = self.page.run()
        page.button[1].click().run()
        self.assertTrue(page.warning)
        page.text_area[0].set_value("Un exemple.")
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"affirmations":[]}')) as send:
            page.button[1].click().run()
        self.assertEqual(send.call_args.args[0].data, b'{"texte":"Un exemple."}')
        self.assertTrue(page.info)
        with patch("urllib.request.urlopen", side_effect=URLError("offline")):
            page.button[1].click().run()
        self.assertTrue(page.error)
        self.assertFalse(page.info)
        self.assertFalse(page.exception)
        with patch("urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.read.side_effect = IncompleteRead(b"")
            page.button[1].click().run()
        self.assertTrue(page.error)
        self.assertFalse(page.exception)

    def test_news_unavailable_does_not_block_analysis(self):
        with patch("urllib.request.urlopen", side_effect=URLError("offline")):
            page = self.page.run()
        self.assertTrue(page.warning)
        page.text_area[0].set_value("Un exemple.")
        with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"affirmations":[]}')) as send:
            page.button[1].click().run()
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[0].get_method(), "POST")
        self.assertTrue(page.info)
        self.assertTrue(page.warning)
        self.assertFalse(page.exception)

import os
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app.analysis import analyze_article, load_passages
from app.main import app
from app.schemas import NewsArticle, NewsResponse
from app.storage import connection, initialize


class AnalysisApiTests(unittest.TestCase):
    def setUp(self):
        self.db_path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        self.enterContext(patch.dict(os.environ, RGPH_DB_PATH=str(self.db_path), NEWSDATA_API_KEY=""))
        passages = load_passages()
        self.analyzer = Mock(
            side_effect=lambda text: analyze_article(text, passages, lambda _: [("P01", 0.99)])
        )
        builder = self.enterContext(patch("app.main.build_article_analyzer", return_value=self.analyzer))
        self.client = self.enterContext(TestClient(app))
        builder.assert_called_once_with(search_articles=None)

    def test_returns_typed_sourced_analysis(self):
        text = "Au 1er septembre 2024, le Maroc comptait 36 828 330 habitants."
        response = self.client.post("/analyses", json={"texte": text})
        self.assertEqual(response.status_code, 200)
        result = response.json()["affirmations"][0]
        self.assertEqual(result["affirmation"], text)
        self.assertEqual(result["statut"], "Appuyée par les sources")
        self.assertEqual(result["preuves"][0]["id"], "P01")
        self.assertTrue(result["preuves"][0]["url"].startswith("https://www.hcp.ma/"))

    def test_history_and_feedback_survive_reopening_database(self):
        article = "Au 1er septembre 2024, le Maroc comptait 36 828 330 habitants."
        response = self.client.post("/analyses", json={"texte": article})
        self.assertEqual(response.status_code, 200)
        with connection(self.db_path) as db:
            db.execute("""INSERT INTO feedback(claim_id, user_id, comment)
                          SELECT claims.id, analyses.user_id, 'Source relue'
                          FROM claims JOIN analyses ON analyses.id = claims.analysis_id""")
        initialize(self.db_path)
        with connection(self.db_path) as db:
            name, text, snapshot, comment = db.execute("""
                SELECT users.name, article, snapshot, comment FROM users
                JOIN analyses ON analyses.user_id = users.id
                JOIN claims ON claims.analysis_id = analyses.id
                JOIN feedback ON feedback.claim_id = claims.id AND feedback.user_id = users.id
            """).fetchone()
        self.assertEqual((name, text, comment), ("local", article, "Source relue"))
        self.assertEqual(json.loads(snapshot), response.json()["affirmations"][0])

    def test_failed_claim_insert_rolls_back_article_and_returns_documented_error(self):
        with connection(self.db_path) as db:
            db.execute("""CREATE TRIGGER fail_save BEFORE INSERT ON claims
                          BEGIN SELECT RAISE(ABORT, 'simulation'); END""")
        with self.assertLogs("app.main", level="ERROR"):
            response = self.client.post("/analyses", json={"texte": "Le Maroc compte 36 habitants."})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"detail": "L’analyse a échoué."})
        with connection(self.db_path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM analyses").fetchone(), (0,))

    def test_empty_missing_oversized_and_non_string_inputs_are_rejected(self):
        for payload in ({}, {"texte": ""}, {"texte": " \n\t "}, {"texte": "a" * 12_001}, {"texte": 42}):
            with self.subTest(payload_type=type(payload.get("texte"))):
                response = self.client.post("/analyses", json=payload)
                self.assertEqual(response.status_code, 422)
        self.analyzer.assert_not_called()

    def test_valid_input_without_extracted_claims_returns_empty_list(self):
        response = self.client.post("/analyses", json={"texte": "À mon avis, le texte est intéressant."})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"affirmations": []})

    def test_processing_error_returns_generic_message(self):
        self.analyzer.side_effect = RuntimeError("détails internes")
        with self.assertLogs("app.main", level="ERROR"):
            response = self.client.post("/analyses", json={"texte": "Le Maroc compte 36 habitants."})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"detail": "L’analyse a échoué."})

    def test_openapi_documents_request_response_and_errors(self):
        schema = self.client.get("/openapi.json").json()
        endpoint = schema["paths"]["/analyses"]["post"]
        self.assertIn("requestBody", endpoint)
        self.assertEqual(set(endpoint["responses"]), {"200", "422", "500"})
        text_schema = schema["components"]["schemas"]["AnalysisRequest"]["properties"]["texte"]
        self.assertEqual(text_schema["maxLength"], 12_000)

    def test_news_uses_newsdata_morocco_feed_and_validates_links(self):
        with patch.dict(os.environ, NEWSDATA_API_KEY="test-key"), patch(
            "app.newsdata.HTTPSConnection"
        ) as transport:
            upstream = MagicMock(status=200)
            upstream.read.return_value = json.dumps({"status": "success", "results": [
                {
                    "title": "Un article",
                    "description": "Un extrait.",
                    "source_name": "Un journal",
                    "pubDate": "2026-11-24 07:00:23",
                    "link": "https://example.com/article",
                },
                {"title": "Lien invalide", "link": "javascript:alert(1)"},
            ]}).encode()
            transport.return_value.getresponse.return_value.__enter__.return_value = upstream
            response = self.client.get("/actualites", params={"q": "économie & emploi"})
            default_response = self.client.get("/actualites")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["articles"], [{
            "title": "Un article", "description": "Un extrait.", "source": "Un journal",
            "published_at": "2026-11-24 07:00:23", "url": "https://example.com/article",
        }])
        transport.assert_called_with("newsdata.io", timeout=10)
        target = urlsplit(transport.return_value.request.call_args_list[0].args[1])
        self.assertEqual(target.path, "/api/1/latest")
        base_params = {"apikey": ["test-key"], "country": ["ma"], "language": ["fr"], "size": ["8"]}
        self.assertEqual(parse_qs(target.query), {**base_params, "q": ["économie & emploi"]})
        self.assertEqual(default_response.status_code, 200)
        default_target = urlsplit(transport.return_value.request.call_args.args[1])
        self.assertEqual(parse_qs(default_target.query), base_params)
        self.assertNotIn("test-key", response.text)
        self.analyzer.assert_not_called()

    def test_news_errors_keep_provider_details_out_of_response(self):
        with patch.dict(os.environ, NEWSDATA_API_KEY=""):
            self.assertEqual(self.client.get("/actualites").status_code, 503)
        with patch.dict(os.environ, NEWSDATA_API_KEY="test-key"), patch(
            "app.newsdata.HTTPSConnection"
        ) as transport:
            upstream = transport.return_value.getresponse.return_value.__enter__.return_value
            upstream.status = 401
            self.assertEqual(self.client.get("/actualites").status_code, 503)
            upstream.status = 429
            self.assertEqual(self.client.get("/actualites").status_code, 429)
            upstream.status = 200
            upstream.read.return_value = b'{"error":{"message":"test-key"}}'
            response = self.client.get("/actualites")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("test-key", response.text)


class NewsEvidenceApiTests(unittest.TestCase):
    def test_news_link_to_official_publication_can_verify_new_value(self):
        url = "https://www.hcp.ma/Resultats-annuels-du-marche-du-travail.html"
        news = NewsResponse(articles=[
            NewsArticle(title="Le taux de chômage au Maroc était de 9 % en 2026.",
                        description=f"Voir {url}.", url="https://example.com/emploi")
        ])
        official = "Le taux de chômage au Maroc était de 14 % en 2026."
        publication = MagicMock(status=200)
        publication.getheader.return_value = "text/html; charset=utf-8"
        publication.headers.get_content_charset.return_value = "utf-8"
        publication.read.return_value = f"<p>{official}</p>".encode()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, NEWSDATA_API_KEY="test-key", RGPH_DB_PATH=str(Path(directory) / "test.sqlite3")),
            patch("app.search.build_e5_ranker", return_value=lambda _: [("P18", 1.0)]),
            patch("app.main.search_news", return_value=news) as search,
            patch("app.hcp.HTTPSConnection") as hcp,
            TestClient(app) as client,
        ):
            hcp.return_value.getresponse.return_value.__enter__.return_value = publication
            response = client.post("/analyses", json={"texte": (
                "Le taux de chômage au Maroc était de 9 % en 2026. "
                "Le taux de chômage au Maroc était de 14 % en 2026."
            )})
        self.assertEqual(response.status_code, 200)
        contradicted, supported = response.json()["affirmations"]
        self.assertEqual(contradicted["statut"], "Contredite")
        self.assertEqual(supported["statut"], "Appuyée par les sources")
        self.assertEqual(contradicted["preuves"][0]["url"], url)
        self.assertEqual(contradicted["preuves"][0]["extrait"], official)
        self.assertEqual(contradicted["articles_consultes"][0]["url"], "https://example.com/emploi")
        search.assert_called_once_with("test-key", "chômage 2026")
        hcp.assert_called_once_with("www.hcp.ma", timeout=4)
        hcp.return_value.request.assert_called_once_with("GET", urlsplit(url).path)

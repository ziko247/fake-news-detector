import unittest
from unittest.mock import Mock, patch

from app.analysis import analyze_article, load_passages
from app.newsdata import NewsError
from app.schemas import NewsArticle, NewsResponse
from app.verdict import Status


class EconomyAnalysisTests(unittest.TestCase):
    def test_annual_claims_match_indicator_population_and_year(self):
        passages = load_passages("corpus-economie.md")
        text = (
            "Le taux de chômage au Maroc était de 13,3 % en 2024. "
            "En 2024, le taux de chômage en milieu rural au Maroc était de 16,9 %. "
            "L'inflation annuelle au Maroc était de 0.8% en 2025. "
            "En 2023, l’inflation annuelle au Maroc était de 0,8 %. "
            "Au premier trimestre, le taux de chômage au Maroc était de 13,3 % en 2024."
        )
        ranking = [(pid, 0.0) for pid in passages]
        results = analyze_article(text, passages, lambda _: ranking)
        self.assertEqual([item["statut"] for item in results], [
            Status.SUPPORTED, Status.CONTRADICTED, Status.SUPPORTED,
            Status.INSUFFICIENT, Status.INSUFFICIENT,
        ])
        self.assertEqual([[p["id"] for p in item["preuves"]] for item in results], [
            ["P18"], ["P21"], ["P23"], [], [],
        ])

    def test_headline_and_lookalike_hcp_links_do_not_verify_claim(self):
        text = "Le taux de chômage au Maroc était de 9 % en 2026."
        search = Mock(return_value=NewsResponse(articles=[
            NewsArticle(title=text, url="https://www.hcp.ma.example.com/chomage.html"),
            NewsArticle(title=text, url="https://example.com/emploi",
                        description="Voir https://www.hcp.ma@example.com/chomage.html"),
        ]))
        with patch("app.analysis.read_publication") as read:
            result, = analyze_article(text, load_passages("corpus-economie.md"), lambda _: [("P18", 1)], search)
        read.assert_not_called()
        self.assertEqual(result["statut"], Status.INSUFFICIENT)
        self.assertFalse(result["preuves"])
        self.assertEqual(len(result["articles_consultes"]), 2)

    def test_news_outage_preserves_local_proof(self):
        text = "Le taux de chômage au Maroc était de 9 % en 2024."
        search = Mock(side_effect=NewsError(429, "Quota"))
        result, = analyze_article(text, load_passages("corpus-economie.md"), lambda _: [("P18", 1)], search)
        self.assertEqual(result["statut"], Status.CONTRADICTED)
        self.assertEqual(result["preuves"][0]["id"], "P18")
        self.assertIn("indisponible", result["recherche_actualites"])

    def test_casablanca_funding_quote_cites_the_audit_and_compares_the_amount(self):
        quote = (
            "À fin mars 2026, l’écart de financement estimé à 940 MDH n’avait pas été entièrement mobilisé, "
            "ajoute le document, relevant que ce financement s’appuie exclusivement sur l’investissement direct "
            "alors qu’il est peu adapté aux besoins durables du système."
        )
        passages = load_passages() | load_passages("corpus-audits.md")
        rank = lambda _: [("P15", 0.9), ("P24", 0.8)]
        supported, contradicted = analyze_article(f"{quote} {quote.replace('940', '990')}", passages, rank)

        self.assertEqual(supported["statut"], Status.SUPPORTED)
        self.assertEqual(contradicted["statut"], Status.CONTRADICTED)
        for result in (supported, contradicted):
            self.assertEqual([p["id"] for p in result["passages_consultes"]], ["P24"])
            proof, = result["preuves"]
            self.assertEqual(proof["id"], "P24")
            self.assertTrue(proof["url"].endswith(".pdf#page=117"))

    def test_unrecognized_funding_claim_searches_news_without_displaying_unrelated_passages(self):
        text = "Le financement du tramway de Rabat atteignait 940 MDH en 2026."
        search = Mock(return_value=NewsResponse(articles=[
            NewsArticle(title=text, url="https://example.com/financement"),
        ]))
        rank = Mock(return_value=[("P15", 1)])
        result, = analyze_article(text, load_passages(), rank, search)

        search.assert_called_once_with("financement 2026")
        rank.assert_not_called()
        self.assertEqual(result["statut"], Status.INSUFFICIENT)
        self.assertEqual(result["preuves"], [])
        self.assertEqual(result["passages_consultes"], [])
        self.assertEqual(len(result["articles_consultes"]), 1)

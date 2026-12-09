"""Analyse les affirmations à partir de publications officielles."""

import re
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from http.client import HTTPException
from pathlib import Path

from .extraction import extract_claims
from .hcp import is_hcp_url, read_publication
from .newsdata import NewsError
from .verdict import EvidenceAssessment, Relation, decide_status

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

COUNT = r"(?P<value>\d{1,3}(?: \d{3})+|\d+)"
DATE = r"(?P<period>1er septembre \d{4})"
YEAR = r"(?P<period>\d{4})"
RATE = r"(?P<value>\d+(?:[,.]\d+)?)"
URBAN = rf"le taux d[’']urbanisation du maroc était de {RATE} % en {YEAR}\."
TRAFFIC_FUNDING = "écart de financement de la circulation à Casablanca"
MARCH_2026 = r"(?P<period>mars 2026)"
AUDIT_PASSAGE = (
    rf"à fin {MARCH_2026}, l[’']écart de financement de la gestion intelligente de la circulation "
    rf"à casablanca était estimé à {COUNT} mdh et restait en partie non mobilisé\."
    r"(?: le financement reposait uniquement sur l[’']investissement direct, "
    r"jugé mal adapté aux besoins durables du système\.)?"
)
AUDIT_QUOTATION = (
    rf"à fin {MARCH_2026}, l[’']écart de financement estimé à {COUNT} mdh "
    r"n[’']avait pas été entièrement mobilisé, ajoute le document, relevant que ce financement "
    r"s[’']appuie exclusivement sur l[’']investissement direct alors qu[’']il est peu adapté aux besoins durables du système\."
)


def annual_rate(subject):
    yield rf"{subject} était de {RATE} ?% en {YEAR}[.!]?"
    yield rf"en {YEAR}, {subject} était de {RATE} ?%[.!]?"


ECONOMY_PATTERNS = [
    (indicator, pattern)
    for indicator, subject in {
        "chômage national": r"le taux de chômage(?: national)? au maroc",
        "chômage urbain": "le taux de chômage en milieu urbain au maroc",
        "chômage rural": "le taux de chômage en milieu rural au maroc",
        "inflation annuelle": r"(?:le taux d[’']inflation annuel|l[’']inflation annuelle) au maroc",
    }.items()
    for pattern in annual_rate(subject)
]
ECONOMY_INDICATORS = {indicator for indicator, _ in ECONOMY_PATTERNS}
NEWS_TOPICS = {
    "population": "population", "ménages": "ménages", "urbanisation": "urbanisation",
    "chômage national": "chômage", "chômage urbain": "chômage", "chômage rural": "chômage",
    "inflation annuelle": "inflation",
    TRAFFIC_FUNDING: "circulation Casablanca financement",
}
GENERAL_NEWS_TOPICS = re.compile(
    r"\b(?:financement|circulation|transport|santé|éducation|énergie|tourisme|agriculture|emploi|budget|sport)\b",
    re.IGNORECASE,
)
MAX_NEWS_SEARCHES = 3

CLAIM_PATTERNS = {
    "population": rf"au {DATE}, le maroc comptait {COUNT} habitants\.",
    "ménages": rf"en {YEAR}, le maroc comptait {COUNT} ménages\.",
    "urbanisation": URBAN,
}
PASSAGE_PATTERNS = {
    "P01": ("population", rf"le recensement de \d{{4}} a établi la population légale du maroc à {COUNT} habitants au {DATE}\."),
    "P11": ("urbanisation", URBAN),
    "P12": ("urbanisation", URBAN),
    "P15": ("ménages", CLAIM_PATTERNS["ménages"]),
    "P24": (TRAFFIC_FUNDING, AUDIT_PASSAGE),
}


@dataclass(frozen=True)
class Fact:
    indicator: str
    period: str
    value: Decimal


@dataclass(frozen=True)
class Passage:
    text: str
    url: str
    fact: Fact | None


def read_fact(text, patterns):
    normalized = " ".join(text.casefold().split())
    for indicator, pattern in patterns:
        match = re.fullmatch(pattern, normalized)
        if match:
            value = Decimal(match["value"].replace(" ", "").replace(",", "."))
            return Fact(indicator, match["period"], value)
    return None


def load_passages(filename="corpus-rgph.md"):
    corpus = (DATA_DIR / filename).read_text(encoding="utf-8")
    urls = dict(re.findall(r"^\| (S\d+) \| \[[^\]]+\]\((https://[^)]+)\)", corpus, re.MULTILINE))
    passages = {}
    for pid, text, source in re.findall(r"^\| (P\d+) \| (.+?) \| [^|]+ \| (S\d+) \|$", corpus, re.MULTILINE):
        patterns = [PASSAGE_PATTERNS[pid]] if pid in PASSAGE_PATTERNS else ECONOMY_PATTERNS
        passages[pid] = Passage(text, urls[source], read_fact(text, patterns))
    if not passages:
        raise ValueError(f"Le corpus {filename} ne contient aucun passage.")
    return passages


def read_claim(sentence):
    return (
        read_fact(sentence, CLAIM_PATTERNS.items())
        or read_fact(sentence, ECONOMY_PATTERNS)
        or read_fact(sentence, ((TRAFFIC_FUNDING, AUDIT_QUOTATION), (TRAFFIC_FUNDING, AUDIT_PASSAGE)))
    )


def news_query(sentence, claim):
    if claim is not None:
        return f"{NEWS_TOPICS[claim.indicator]} {claim.period[-4:]}"
    topic = GENERAL_NEWS_TOPICS.search(sentence)
    if topic:
        year = re.search(r"\b(?:19|20)\d{2}\b", sentence)
        return f"{topic[0].casefold()} {year[0] if year else ''}".strip()
    return None


def referenced_publication(articles):
    for article in articles:
        links = [str(article.url)]
        links.extend(re.findall(r'https://[^\s<>"\])…]+', article.description or ""))
        for link in links:
            url = link.rstrip(".,;")
            if is_hcp_url(url):
                return url
    return None


def analyze_article(text, passages, rank_passages, search_articles=None):
    results = []
    news_cache = {}
    news_unavailable = False
    for sentence in extract_claims(text):
        claim = read_claim(sentence)
        assessments = []
        proofs = []
        candidates = []
        ranked = rank_passages(sentence) if claim is not None else []
        if claim is not None and claim.indicator == TRAFFIC_FUNDING:
            ranked = [item for item in ranked if same_scope(claim, passages[item[0]].fact)]
        elif claim is not None and claim.indicator in ECONOMY_INDICATORS:
            ranked = sorted(ranked, key=lambda item: not same_scope(claim, passages[item[0]].fact))
        selected = [(pid, passages[pid]) for pid, _ in ranked[:3]]
        articles, news_message = [], None
        query = news_query(sentence, claim) if search_articles is not None else None
        if query:
            if query not in news_cache and not news_unavailable and len(news_cache) < MAX_NEWS_SEARCHES:
                try:
                    found = search_articles(query).articles
                except (NewsError, OSError, HTTPException, ValueError):
                    news_unavailable = True
                else:
                    url = referenced_publication(found)
                    official = [
                        Passage(excerpt, url, read_claim(excerpt))
                        for excerpt in extract_claims(read_publication(url))
                    ] if url else []
                    news_cache[query] = (found, official)
            if query in news_cache:
                articles, official = news_cache[query]
                matching = [passage for passage in official if same_scope(claim, passage.fact)]
                selected.extend((f"HCP-web-{index}", passage) for index, passage in enumerate(matching, 1))
                if not articles:
                    news_message = "NewsData.io n’a trouvé aucun article pour cette recherche."
                elif claim is None:
                    news_message = "Articles trouvés sur ce sujet. Le prototype ne sait pas encore vérifier ce type d’affirmation."
                elif not matching and not any(same_scope(claim, passage.fact) for _, passage in selected):
                    news_message = "Aucun chiffre comparable n’a été vérifié dans une publication du HCP liée aux articles."
            elif news_unavailable:
                news_message = "La recherche d’actualités est indisponible. L’analyse s’appuie sur le corpus local."
            else:
                news_message = "La limite de recherches d’actualités par analyse est atteinte."
        for pid, passage in selected:
            candidate = {"id": pid, "extrait": passage.text, "url": passage.url}
            candidates.append(candidate)
            fact = passage.fact
            if not same_scope(claim, fact):
                continue
            relation = Relation.SUPPORTS if claim.value == fact.value else Relation.CONTRADICTS
            assessments.append(EvidenceAssessment(relation, same_scope=True, sufficient=True))
            proofs.append({**candidate, "relation": relation})

        decision = decide_status(True, assessments)
        reason = decision.reason
        if claim is None:
            reason = "Le prototype ne dispose pas encore d’une règle pour comparer cette affirmation à ses sources."
        elif not proofs:
            reason = f"Les passages consultés ne donnent pas la valeur de cet indicateur pour la période « {claim.period} »."
        results.append({
            "affirmation": sentence,
            "statut": decision.status,
            "explication": reason,
            "preuves": proofs,
            "passages_consultes": candidates,
            "articles_consultes": articles,
            "recherche_actualites": news_message,
        })
    return results



def same_scope(claim, fact):
    return claim is not None and fact is not None and (
        claim.indicator, claim.period
    ) == (fact.indicator, fact.period)


def build_article_analyzer(search_articles=None):
    from .search import build_e5_ranker

    passages = load_passages() | load_passages("corpus-economie.md") | load_passages("corpus-audits.md")
    rank = build_e5_ranker([(pid, passage.text) for pid, passage in passages.items()])
    return partial(analyze_article, passages=passages, rank_passages=rank, search_articles=search_articles)

"""Interface de vérification des chiffres du Maroc."""

import os
from html import escape
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import streamlit as st

from app.schemas import AnalysisRequest, AnalysisResponse, NewsResponse

st.set_page_config(page_title="Vérifier un article · Maroc", layout="wide")
st.html(Path(__file__).with_name("style.css"))
st.title("Vérifier les chiffres du Maroc")
st.write("Vérifiez des chiffres d’articles sur le Maroc à partir de publications officielles.")
article_key = "article_text"
news_page_size = 4
endpoint = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def load_news_article(article):
    excerpt = "\n\n".join(part.strip() for part in (article.title, article.description or "") if part.strip())
    st.session_state[article_key] = excerpt[:12_000]
    st.session_state.pop("analysis", None)


def show_more_news():
    st.session_state.news_visible_count = st.session_state.get("news_visible_count", news_page_size) + news_page_size


def show_passage(passage):
    st.text(passage.extrait)
    source = "de la Cour des comptes" if urlsplit(passage.url).hostname == "www.courdescomptes.ma" else "du HCP"
    st.markdown(f"[Ouvrir la publication {source} ({passage.id})]({passage.url})")


def render_verification():
    st.header("Vérifier un texte", anchor=False)
    demo_files = {
        "Recensement": "demo-rgph.txt",
        "Chômage et inflation": "demo-economie.txt",
    }
    with st.expander("Exemples de démonstration"):
        demo = st.selectbox("Thème de la démonstration", demo_files)
        if st.button("Charger l’article de démonstration"):
            demo_path = Path(__file__).resolve().parents[1] / "data" / demo_files[demo]
            st.session_state[article_key] = demo_path.read_text(encoding="utf-8")
            st.session_state.pop("analysis", None)
    with st.form("article", border=True):
        text = st.text_area(
            "Texte de l’article", height=200, key=article_key, max_chars=12_000,
            placeholder="Au 1er septembre 2024, le Maroc comptait 36 828 330 habitants.",
            help="Le prototype vérifie certaines formulations chiffrées, dont les taux annuels de chômage et d’inflation.",
        )
        st.caption("Le texte et les résultats sont enregistrés dans la base locale du serveur.")
        submitted = st.form_submit_button("Analyser le texte", type="primary")

    if submitted:
        st.session_state.pop("analysis", None)
        if not text.strip():
            st.warning("Collez un article avant de lancer l’analyse.")
        else:
            try:
                payload = AnalysisRequest(texte=text).model_dump_json().encode("utf-8")
                request = Request(f"{endpoint}/analyses", data=payload, headers={"Content-Type": "application/json"})
                with st.spinner("Vérification des sources et recherche d’actualités…"), urlopen(request, timeout=60) as reply:
                    st.session_state.analysis = AnalysisResponse.model_validate_json(reply.read())
            except HTTPError as error:
                if error.code == 422:
                    st.error("Le texte a été refusé. Vérifiez la saisie et la limite de 12 000 caractères.")
                else:
                    st.error("Le service d’analyse a rencontré une erreur. Réessayez dans un instant.")
            except (URLError, OSError, HTTPException):
                st.error("Le service d’analyse ne répond pas. Vérifiez que FastAPI est lancé, puis réessayez.")
            except ValueError:
                st.error("L’échange avec le service d’analyse est invalide.")

    if "analysis" in st.session_state:
        st.divider()
        st.header("Résultats de l’analyse")
        claims = st.session_state.analysis.affirmations
        if not claims:
            st.info("Aucune affirmation chiffrée à vérifier n’a été repérée dans ce texte.")
        else:
            st.caption("Les preuves viennent des publications officielles citées. Les actualités donnent des pistes de recherche.")
        for claim in claims:
            colors = {"Appuyée par les sources": "green", "Contredite": "red"}
            st.badge(claim.statut.value, color=colors.get(claim.statut, "gray"))
            st.text(claim.affirmation)
            st.write(claim.explication)
            proof_ids = {proof.id for proof in claim.preuves}
            for proof in claim.preuves:
                st.caption(f"Preuve de {proof.relation}" if proof.relation != "appui" else "Preuve d’appui")
                show_passage(proof)
            others = [p for p in claim.passages_consultes if p.id not in proof_ids]
            if others:
                with st.expander("Passages consultés sans valeur de preuve"):
                    for passage in others:
                        show_passage(passage)
            if claim.recherche_actualites:
                st.caption(claim.recherche_actualites)
            if claim.articles_consultes:
                with st.expander(f"Actualités consultées ({len(claim.articles_consultes)})"):
                    for article in claim.articles_consultes:
                        st.text(article.title)
                        if article.source:
                            st.caption(article.source)
                        st.link_button("Lire l’article", str(article.url))
            st.divider()


def render_news():
    st.header("Actualités du Maroc", anchor=False)
    st.caption("Articles récents en français via NewsData.io.")
    with st.form("news_search", border=False):
        with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
            keywords = st.text_input(
                "Mots-clés", max_chars=100, placeholder="Ex. chômage, transport",
                help="Laissez le champ vide pour actualiser le fil.",
            )
            search_requested = st.form_submit_button("Chercher des articles")

    if search_requested or "news" not in st.session_state:
        st.session_state.news = None
        st.session_state.news_visible_count = news_page_size
        st.session_state.pop("news_error", None)
        query = urlencode({"q": keywords.strip()})
        try:
            with st.spinner("Chargement des actualités…"), urlopen(f"{endpoint}/actualites?{query}", timeout=15) as reply:
                st.session_state.news = NewsResponse.model_validate_json(reply.read())
        except HTTPError as error:
            messages = {
                429: "La limite de requêtes NewsData.io est atteinte.",
                503: "Vérifiez que FastAPI utilise une clé NewsData.io valide.",
            }
            st.session_state.news_error = messages.get(
                error.code, "La recherche d’articles a échoué. Réessayez dans un instant."
            )
        except (URLError, OSError, HTTPException, ValueError):
            st.session_state.news_error = "Le service de recherche d’articles est indisponible."

    if "news_error" in st.session_state:
        st.warning(st.session_state.news_error)
        return
    articles = st.session_state.news.articles
    if not articles:
        st.info("Aucun article trouvé. Essayez d’autres mots-clés.")
        return
    limit = st.session_state.get("news_visible_count", news_page_size)
    with st.container(key="article_grid"):
        for index, article in enumerate(articles[:limit]):
            with st.container(border=True, key=f"article_card_{index}"):
                st.html(f'<h3 class="news-title">{escape(article.title)}</h3>')
                publication_date = article.published_at[:10] if article.published_at else None
                details = [escape(value) for value in (article.source, publication_date) if value]
                if details:
                    st.html(f'<p class="news-meta">{", ".join(details)}</p>')
                if article.description:
                    st.html(f'<p class="news-excerpt">{escape(article.description)}</p>')
                with st.container(horizontal=True, gap="small"):
                    st.link_button("Lire l’article", str(article.url))
                    st.button("Charger l’extrait", key=f"news_{index}", on_click=load_news_article, args=(article,))
    if limit < len(articles):
        st.button("Voir plus", key="more_news", on_click=show_more_news)


# The form comes first in the document and on mobile. CSS places the feed on the left on desktop.
with st.container(key="verification_workspace"):
    verification_column, news_column = st.columns([1, 1.35], gap="medium")
    with verification_column:
        render_verification()
    with news_column:
        render_news()

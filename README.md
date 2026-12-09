# Plateforme intelligente de détection des informations trompeuses

Colle un article en français pour vérifier certains chiffres sur le Maroc. L’application compare les affirmations à des publications officielles, dont celles du Haut-Commissariat au Plan (HCP) et le rapport de la Cour des comptes sur la circulation à Casablanca.

## Lancer la démo sur Windows

Ouvre PowerShell dans le dossier du projet. Si l’environnement `.venv` est déjà prêt, passe au démarrage de FastAPI.

### Première installation

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
```

### API FastAPI en local

Dans le premier terminal, lance cette commande et attends `Application startup complete`. Au premier lancement, FastAPI peut télécharger le modèle E5.

```powershell
& .venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Interface Streamlit en local

Laisse FastAPI tourner. Dans un deuxième terminal, toujours dans le dossier du projet, lance Streamlit.

```powershell
& .venv/Scripts/python.exe -m streamlit run frontend/streamlit_app.py --server.address 127.0.0.1 --server.port 8502
```

Ouvre [Streamlit sur le port 8502](http://127.0.0.1:8502). Sous **Exemples de démonstration**, choisis **Recensement**, clique sur **Charger l’article de démonstration**, puis sur **Analyser le texte**. La démo donne une affirmation appuyée, une contredite et une insuffisamment documentée. [Résultats attendus des démos](docs/notes-techniques.md#résultats-attendus-des-démos)

## Fil d’actualités

Pour charger le fil, renseigne `NEWSDATA_API_KEY` dans `.env` à la racine. Tu peux partir de [l’exemple de configuration](.env.example). Redémarre FastAPI après avoir modifié la clé.

Dans le fil, **Charger l’extrait** copie le titre et le résumé dans le formulaire. Si le fil est indisponible, vérifie que [FastAPI répond](http://127.0.0.1:8000/docs), puis recharge la page.

Pendant l’analyse, l’application recherche aussi des articles sur les thèmes qu’elle reconnaît, comme le financement ou le transport. Elle affiche les résultats de recherche sous le verdict. Si un article contient un lien HTML vers le HCP, l’application peut lire la publication et comparer un chiffre correspondant. Le corpus local reste utilisable lorsque la recherche est indisponible.

## Pour aller plus loin

- [Guide du pipeline](docs/pipeline.md) pour suivre une affirmation depuis le formulaire jusqu’au verdict.
- [Notes techniques](docs/notes-techniques.md) pour les démos, les commandes de test et les résultats des expériences.
- [Feuille de route](docs/feuille-de-route.md) pour les tâches réalisées, les prochaines étapes et les exigences du cours.

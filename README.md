# Solution Décisionnelle Open Source & Cloud — Maison du Droit de Vannes

**Développeurs :**
- Mohamed Amar Razzaki | BUT 3 Science des Données (VCOD)
- Nathan Le Bolloch | BUT 3 Science des Données (VCOD)

**Application en ligne :** [Accéder à l'application Maison du Droit de Vannes](https://maison-du-droit-vannes-lqzmemrlkztd4t4rpcbz7m.streamlit.app/)

---

## Architecture pour le client

### 1. Base de données SGBDR Client-Serveur
- **Moteur :** PostgreSQL hébergé sur [Neon](https://console.neon.tech/) (offre gratuite)
- **Nom de la base :** `neondb`
- **Structure :**
  - **Données d'activité :** `entretien`, `demande`, `solution`
  - **Métabase dynamique :** `rubrique`, `variable`, `modalite`, `valeurs_c`, `plage`
  - **Référentiel géographique :** `agglo`, `commune`, `quartier`
  - **Qualité des données :** `anomalie_import`

### 2. Application Web Client
- **Technologies :** Python, Streamlit etc
- **Hébergement :** déploiement gratuit sur **Streamlit Community Cloud**
- **URL de production :** `https://maison-du-droit-vannes-lqzmemrlkztd4t4rpcbz7m.streamlit.app/`

---

## Fonctionnalités et onglets de l'application

### Barre latérale — Filtres d'analyse
Accessible en permanence sur la gauche de l'écran, elle met à jour dynamiquement l'ensemble des indicateurs, graphiques et exports :
- **Année(s)** d'exercice
- **Bilans prédéfinis (Financeurs) :** Tous les entretiens, Quartiers Prioritaires (QPV), Jeunes (-25 ans), Public CAF (familles avec enfant), Ville de Vannes, Permanences et Territoires AQTA / Questembert Communauté
- **Filtres combinables :** Territoire (EPCI / Agglomération), Lieu de permanence, Mode d'entretien et Mois

### 1. Tableau de bord dataviz
Synthèse de l'activité de la Maison du Droit :
- **Indicateurs clés (KPI) :** nombre d'entretiens qualifiés (4 095 sur 2024), volume de demandes enregistrées (5 405, soit 1,32 demande par entretien), part des femmes (62,2 %) et part du public résidant en QPV (11,8 %).
- **Visualisations interactives :** évolution mensuelle empilée par mode d'entretien, répartition par domaine de droit, profil sociodémographique (tranches d'âge et principales ressources) et répartition territoriale par EPCI.
- **Exploration détaillée :** tableaux dynamiques des natures de demandes (filtrables par domaine) et des solutions / orientations apportées.

### 2. Saisie entretien
Formulaire de saisie quotidienne directement piloté par la métabase PostgreSQL (`MODALITE`, `VALEURS_C`, `PLAGE`, `VARIABLE`) :
- Listes déroulantes normalisées avec valeur par défaut (`Vannes`) et contrôle des bornes numériques (0 à 13 enfants).
- Saisie multi-demandes et multi-solutions par ordre de priorité, avec enregistrement immédiat dans `entretien`, `demande` et `solution`.

### 3. Profils des appelants (AFC)
Module d'Analyse Factorielle des Correspondances permettant d'identifier les associations entre les **domaines de droit** et le profil des usagers :
- Choix de la variable de croisement : tranche d'âge, ressource principale, catégorie socioprofessionnelle ou territoire (EPCI).
- Projection interactive sur le premier plan factoriel avec part d'inertie expliquée et affichage du tableau de contingence associé.

### 4. Export Excel
Export instantané au format `.xlsx` correspondant exactement aux filtres actifs, structuré en plusieurs onglets (`Entretiens`, `Demandes`, `Solutions`, `Synthese_Domaines`, `Synthese_Territoires`), accompagné d'un aperçu des données.

### 5. Journal d'audit ETL
Suivi transparent de la qualité des données issues des fichiers Excel historiques :
- Synthèse des valeurs atypiques consignées.
- Filtrage par champ avec localisation précise (onglet mensuel, cellule Excel, numéro de fiche) et téléchargement du rapport au format `.csv`.

---

## Lancement en local

1. Ouvrir **PowerShell** dans le dossier du projet.
2. Installer les dépendances listées dans `requirements.txt` :
   ```powershell
   pip install -r requirements.txt
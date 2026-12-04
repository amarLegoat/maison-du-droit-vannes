import io
import os
from datetime import date
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from db_adapter import UniversalDB

# Configuration de la page et habillage CSS
st.set_page_config(
    page_title="Maison du Droit de Vannes — Point Justice",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .block-container {
        padding-top: 1.2rem !important;
    }
    section[data-testid="stSidebar"] > div:first-child {
        padding-top: 0.5rem !important;
    }
    div[data-testid="stSidebarHeader"] {
        height: 1.5rem;
        min-height: 1.5rem;
        padding: 0 !important;
    }
    .main-header {
        background: linear-gradient(90deg, #1E3A5F 0%, #2B547E 100%);
        padding: 1.2rem 1.5rem;
        border-radius: 10px;
        color: white;
        margin-bottom: 1.2rem;
    }
    .main-header h1 { color: white; font-size: 1.7rem; margin: 0; }
    .main-header p { color: #DCE6F1; margin: 0.2rem 0 0 0; font-size: 0.95rem; }
    div[data-testid="metric-container"] {
        background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        padding: 0.8rem 1rem;
        border-radius: 8px;
    }
</style>
""", unsafe_allow_html=True)


# Dictionnaires d'affichage et de regroupement par grande famille
MOIS_LABELS = {
    1: "01 - Janvier", 2: "02 - Février", 3: "03 - Mars", 4: "04 - Avril",
    5: "05 - Mai", 6: "06 - Juin", 7: "07 - Juillet", 8: "08 - Août",
    9: "09 - Septembre", 10: "10 - Octobre", 11: "11 - Novembre", 12: "12 - Décembre",
}

DOMAINES_DROIT = {
    "1": "Droit de la famille / des personnes",
    "2": "Droit du logement",
    "3": "Droit de la consommation",
    "4": "Autres domaines du droit civil",
    "5": "Droit du travail / affaires / associations",
    "6": "Droit de la protection sociale",
    "7": "Droit pénal",
    "8": "Droit administratif",
    "9": "Démarches et formalités",
}

CATEGORIES_SOLUTIONS = {
    "1": "Information",
    "2": "Aide aux démarches",
    "3": "Aide à la rédaction",
    "4": "Orientation professionnel du droit",
    "5": "Orientation MARD",
    "6": "Orientation administration",
    "7": "Orientation association",
    "8": "Orientation santé / social",
    "9": "Orientation organisme privé",
}


def recuperer_url_bdd():
    """Lit la chaîne de connexion dans les secrets Streamlit ou les variables d'environnement."""
    try:
        if "DATABASE_URL" in st.secrets:
            return str(st.secrets["DATABASE_URL"]).strip()
    except Exception:
        pass
    return os.environ.get("DATABASE_URL", "").strip() or "sqlite:///maison_droit.db"


def nettoyer_code(valeur):
    """Transforme une valeur brute (ex: 1.0) en code texte propre ('1')."""
    if pd.isna(valeur):
        return None
    texte = str(valeur).strip()
    if not texte or texte.lower() == "none":
        return None
    if texte.endswith(".0") and texte[:-2].isdigit():
        return texte[:-2]
    return texte


def retirer_prefixe(libelle, prefixe):
    """Enlève le nom du domaine au début d'un sous-libellé pour alléger les tableaux."""
    if libelle and prefixe and libelle.startswith(prefixe) and len(libelle) > len(prefixe):
        return libelle[len(prefixe):].strip(" -:")
    return libelle


def charger_metabase(db):
    """Charge les tables de métadonnées (MODALITE, VALEURS_C, VARIABLE, PLAGE) et la géographie."""
    df_modalites = db.read_df("SELECT UPPER(tab) AS tab, pos, TRIM(code) AS code, pos_m, TRIM(lib_m) AS lib_m FROM modalite ORDER BY tab, pos, pos_m")
    df_chaines = db.read_df("SELECT UPPER(tab) AS tab, pos, pos_c, TRIM(lib) AS lib FROM valeurs_c ORDER BY tab, pos, pos_c")
    df_variables = db.read_df("SELECT UPPER(tab) AS tab, pos, defval FROM variable")
    df_plages = db.read_df("SELECT UPPER(tab) AS tab, pos, val_min, val_max FROM plage")
    df_agglos = db.read_df("SELECT code_a, nom_a, acronyme FROM agglo")
    df_communes = db.read_df("SELECT code_c, nom_c, code_a FROM commune")
    df_quartiers = db.read_df("SELECT code_q, nom_q, code_c FROM quartier")

    # Dictionnaires des modalités : {(TABLE, POSITION): {code: libellé}}
    modalites = {}
    for table, pos, code, libelle in zip(df_modalites["tab"], df_modalites["pos"], df_modalites["code"], df_modalites["lib_m"]):
        cle = (str(table), int(pos))
        if cle not in modalites:
            modalites[cle] = {}
        modalites[cle][str(code)] = str(libelle)

    # Listes de valeurs texte (communes et partenaires)
    listes_chaines = {}
    chaines_par_pos = {}
    for table, pos, pos_c, libelle in zip(df_chaines["tab"], df_chaines["pos"], df_chaines["pos_c"], df_chaines["lib"]):
        cle = (str(table), int(pos))
        listes_chaines.setdefault(cle, []).append(str(libelle))
        chaines_par_pos.setdefault(cle, {})[int(pos_c)] = str(libelle)

    # Valeurs par défaut (ex: Vannes via defval = 261) et bornes numériques (enfants)
    valeurs_defaut = {}
    for table, pos, defval in zip(df_variables["tab"], df_variables["pos"], df_variables["defval"]):
        if pd.notna(defval):
            valeurs_defaut[(str(table), int(pos))] = int(defval)

    plage_enfants = (0, 13)
    if len(df_plages) > 0:
        ligne_plage = df_plages[(df_plages["tab"] == "ENTRETIEN") & (df_plages["pos"].astype(int) == 9)]
        if len(ligne_plage) > 0:
            plage_enfants = (int(ligne_plage.iloc[0]["val_min"]), int(ligne_plage.iloc[0]["val_max"]))

    # Référentiel géographique : EPCI, communes et quartiers prioritaires (QPV)
    libelles_agglo = {}
    for code_a, nom_a, acronyme in zip(df_agglos["code_a"], df_agglos["nom_a"], df_agglos["acronyme"]):
        acro_propre = str(acronyme).strip() if pd.notna(acronyme) else ""
        nom_propre = str(nom_a).strip()
        libelles_agglo[int(code_a)] = f"{acro_propre} — {nom_propre}" if acro_propre else nom_propre

    commune_vers_epci = {}
    code_commune_vers_nom = {}
    code_commune_vers_epci = {}
    for code_c, nom_c, code_a in zip(df_communes["code_c"], df_communes["nom_c"], df_communes["code_a"]):
        id_com = int(code_c)
        nom_com = str(nom_c).strip()
        code_commune_vers_nom[id_com] = nom_com
        if pd.notna(code_a):
            epci = libelles_agglo.get(int(code_a), "Autres communes du Morbihan (56)")
        elif nom_com.upper().startswith("HORS 56"):
            epci = "Hors Morbihan (Hors 56)"
        else:
            epci = "Autres communes du Morbihan (56)"
        commune_vers_epci[nom_com] = epci
        code_commune_vers_epci[id_com] = epci

    infos_qpv = {}
    for nom_q, code_c in zip(df_quartiers["nom_q"], df_quartiers["code_c"]):
        nom_quartier = str(nom_q).strip()
        id_com = int(code_c)
        infos_qpv[nom_quartier] = (
            code_commune_vers_nom.get(id_com, nom_quartier),
            code_commune_vers_epci.get(id_com, "Autres communes du Morbihan (56)"),
            nom_quartier,
        )

    return {
        "modalites": modalites,
        "listes_chaines": listes_chaines,
        "chaines_par_pos": chaines_par_pos,
        "valeurs_defaut": valeurs_defaut,
        "plage_enfants": plage_enfants,
        "commune_vers_epci": commune_vers_epci,
        "infos_qpv": infos_qpv,
    }


def construire_entretiens(df_brut, metabase):
    """Enrichit la table ENTRETIEN avec les libellés de la métabase et le rattachement territorial."""
    colonnes_attendues = [
        "id_entretien", "date_entretien", "annee", "mois", "mois_label",
        "nb_enfants_charge", "code_mode", "mode", "duree", "sexe", "code_age", "age",
        "vient_pour", "situation_familiale", "modele_familial", "profession",
        "code_ressource", "ressource", "code_origine", "origine",
        "commune_brute", "commune", "epci", "quartier", "est_qpv",
        "lieu_permanence", "partenaire",
    ]
    if len(df_brut) == 0:
        return pd.DataFrame(columns=colonnes_attendues)

    modalites = metabase["modalites"]
    commune_vers_epci = metabase["commune_vers_epci"]
    infos_qpv = metabase["infos_qpv"]

    df = pd.DataFrame()
    df["id_entretien"] = pd.to_numeric(df_brut["num"], errors="coerce").astype("Int64")
    dates = pd.to_datetime(df_brut["date_ent"], errors="coerce")
    df["date_entretien"] = dates.dt.strftime("%Y-%m-%d")
    df["annee"] = dates.dt.year.astype("Int64")
    df["mois"] = dates.dt.month.astype("Int64")
    df["mois_label"] = df["mois"].map(MOIS_LABELS)
    df["nb_enfants_charge"] = pd.to_numeric(df_brut["enfant"], errors="coerce")

    # Traduction des codes en libellés lisibles depuis MODALITE
    df["code_mode"] = df_brut["mode"].map(nettoyer_code)
    df["mode"] = df["code_mode"].map(modalites.get(("ENTRETIEN", 3), {}))
    df["duree"] = df_brut["duree"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 4), {}))
    df["sexe"] = df_brut["sexe"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 5), {}))
    df["code_age"] = df_brut["age"].map(nettoyer_code).fillna("nc")
    df["age"] = df["code_age"].map(modalites.get(("ENTRETIEN", 6), {})).fillna("Non renseigné")
    df["vient_pour"] = df_brut["vient_pr"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 7), {}))
    df["situation_familiale"] = df_brut["sit_fam"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 8), {}))
    df["modele_familial"] = df_brut["modele_fam"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 10), {}))
    df["profession"] = df_brut["profession"].map(nettoyer_code).map(modalites.get(("ENTRETIEN", 11), {}))
    df["code_ressource"] = df_brut["ress"].map(nettoyer_code).fillna("11")
    df["ressource"] = df["code_ressource"].map(modalites.get(("ENTRETIEN", 12), {})).fillna("Non renseigné")
    df["code_origine"] = df_brut["origine"].map(nettoyer_code)
    df["origine"] = df["code_origine"].map(modalites.get(("ENTRETIEN", 13), {}))

    # Résolution géographique : commune -> EPCI + repérage des quartiers QPV
    communes_brutes = df_brut["commune"].fillna("").astype(str).str.strip()
    df["commune_brute"] = communes_brutes.replace("", np.nan)

    liste_communes, liste_epcis, liste_quartiers, liste_qpv = [], [], [], []
    for valeur_commune in communes_brutes:
        if not valeur_commune:
            liste_communes.append(None)
            liste_epcis.append(None)
            liste_quartiers.append(None)
            liste_qpv.append(0)
        elif valeur_commune in infos_qpv:
            commune_parente, epci, nom_quartier = infos_qpv[valeur_commune]
            liste_communes.append(commune_parente)
            liste_epcis.append(epci)
            liste_quartiers.append(nom_quartier)
            liste_qpv.append(1)
        elif valeur_commune in commune_vers_epci:
            liste_communes.append(valeur_commune)
            liste_epcis.append(commune_vers_epci[valeur_commune])
            liste_quartiers.append(None)
            liste_qpv.append(0)
        else:
            epci_defaut = "Hors Morbihan (Hors 56)" if "HORS 56" in valeur_commune.upper() else "Autres communes du Morbihan (56)"
            liste_communes.append(valeur_commune)
            liste_epcis.append(epci_defaut)
            liste_quartiers.append(None)
            liste_qpv.append(0)

    df["commune"] = liste_communes
    df["epci"] = liste_epcis
    df["quartier"] = liste_quartiers
    df["est_qpv"] = liste_qpv

    # Déduction du lieu de permanence à partir du partenaire
    partenaires = df_brut["partenaire"].fillna("Néant").astype(str).str.strip()
    df["partenaire"] = partenaires
    df["lieu_permanence"] = np.where(
        partenaires == "PJ AQTA", "PJ AQTA",
        np.where(partenaires == "PJ Questembert", "PJ Questembert", "Maison du Droit Vannes"),
    )
    return df


def construire_demandes_solutions(df_demandes_brut, df_solutions_brut, modalites):
    """Enrichit les tables DEMANDE et SOLUTION avec leurs grands domaines et libellés."""
    ref_demandes = modalites.get(("DEMANDE", 3), {})
    if len(df_demandes_brut) > 0:
        df_demandes = pd.DataFrame()
        df_demandes["id_entretien"] = pd.to_numeric(df_demandes_brut["num"], errors="coerce").astype("Int64")
        df_demandes["ordre_demande"] = pd.to_numeric(df_demandes_brut["pos"], errors="coerce").astype("Int64")
        df_demandes["code_demande"] = df_demandes_brut["nature"].map(nettoyer_code)
        df_demandes["code_domaine"] = df_demandes["code_demande"].astype(str).str[0]
        df_demandes["libelle_domaine"] = df_demandes["code_domaine"].map(DOMAINES_DROIT).fillna("Autre")
        df_demandes["libelle_demande"] = [
            retirer_prefixe(ref_demandes.get(code, code or ""), DOMAINES_DROIT.get(dom, ""))
            for code, dom in zip(df_demandes["code_demande"], df_demandes["code_domaine"])
        ]
    else:
        df_demandes = pd.DataFrame(columns=["id_entretien", "ordre_demande", "code_demande", "code_domaine", "libelle_domaine", "libelle_demande"])

    ref_solutions = modalites.get(("SOLUTION", 3), {})
    if len(df_solutions_brut) > 0:
        df_solutions = pd.DataFrame()
        df_solutions["id_entretien"] = pd.to_numeric(df_solutions_brut["num"], errors="coerce").astype("Int64")
        df_solutions["ordre_reponse"] = pd.to_numeric(df_solutions_brut["pos"], errors="coerce").astype("Int64")
        df_solutions["code_reponse"] = df_solutions_brut["nature"].map(nettoyer_code)
        df_solutions["code_cat_reponse"] = df_solutions["code_reponse"].astype(str).str[0]
        df_solutions["libelle_cat_reponse"] = df_solutions["code_cat_reponse"].map(CATEGORIES_SOLUTIONS).fillna("Autre")
        df_solutions["libelle_reponse"] = [
            retirer_prefixe(ref_solutions.get(code, code or ""), CATEGORIES_SOLUTIONS.get(cat, ""))
            for code, cat in zip(df_solutions["code_reponse"], df_solutions["code_cat_reponse"])
        ]
    else:
        df_solutions = pd.DataFrame(columns=["id_entretien", "ordre_reponse", "code_reponse", "code_cat_reponse", "libelle_cat_reponse", "libelle_reponse"])

    return df_demandes, df_solutions


@st.cache_data(ttl=600)
def charger_donnees(url_bdd):
    """Charge toutes les tables en mémoire avec un cache de 10 minutes."""
    db = UniversalDB(url_bdd)
    df_entretiens_brut = db.read_df("""
        SELECT num, date_ent, mode, duree, sexe, age, vient_pr,
               sit_fam, enfant, modele_fam, profession, ress,
               origine, commune, partenaire
        FROM entretien
        ORDER BY num
    """)
    df_demandes_brut = db.read_df("SELECT num, pos, nature FROM demande")
    df_solutions_brut = db.read_df("SELECT num, pos, nature FROM solution")
    metabase = charger_metabase(db)

    try:
        df_anomalies = db.read_df("SELECT * FROM anomalie_import ORDER BY id_anomalie")
    except Exception:
        df_anomalies = pd.DataFrame()
    db.close()

    df_entretiens = construire_entretiens(df_entretiens_brut, metabase)
    df_demandes, df_solutions = construire_demandes_solutions(df_demandes_brut, df_solutions_brut, metabase["modalites"])
    return df_entretiens, df_demandes, df_solutions, df_anomalies, metabase


# Connexion et chargement initial
URL_BDD = recuperer_url_bdd()
try:
    df_entretiens, df_demandes, df_solutions, df_anomalies, metabase = charger_donnees(URL_BDD)
except Exception as erreur:
    st.error("Impossible d'accéder à la base de données pour le moment. Veuillez réessayer.")
    with st.expander("Détail technique"):
        st.code(str(erreur))
    st.stop()

# Bandeau principal
st.markdown("""
<div class="main-header">
    <h1>Maison du Droit de Vannes — Point Justice</h1>
    <p>Suivi des entretiens, Bilans territoriaux et financeurs, Saisie quotidienne et Analyse des profils</p>
</div>
""", unsafe_allow_html=True)



# Barre latérale : logo, titre et filtres globaux
chemin_logo = os.path.join(os.path.dirname(__file__), "logo_maison_droit.png")
if os.path.exists(chemin_logo):
    st.sidebar.image(chemin_logo, width=210)
    st.sidebar.divider()
st.sidebar.header("Filtres d'analyse")

annees_disponibles = sorted(df_entretiens["annee"].dropna().astype(int).unique().tolist()) if len(df_entretiens) > 0 else [2024]
annees_selectionnees = st.sidebar.multiselect("Année(s)", annees_disponibles, default=annees_disponibles)

bilan_selectionne = st.sidebar.selectbox(
    "Bilan prédéfini (Financeurs)",
    [
        "Tous les entretiens",
        "Quartiers Prioritaires (QPV)",
        "Jeunes (-25 ans)",
        "Public CAF (Familles avec enfant(s))",
        "Ville de Vannes",
        "Permanences PJ AQTA",
        "Territoire AQTA (Habitants)",
        "Permanences PJ Questembert",
        "Territoire Questembert Communauté",
    ],
)

liste_epci = ["Tous"] + sorted(df_entretiens["epci"].dropna().unique().tolist())
epci_selectionne = st.sidebar.selectbox("Territoire (EPCI / Agglomération)", liste_epci)

liste_lieux = ["Tous"] + sorted(df_entretiens["lieu_permanence"].dropna().unique().tolist())
lieu_selectionne = st.sidebar.selectbox("Lieu de permanence", liste_lieux)

liste_modes = sorted(df_entretiens["mode"].dropna().unique().tolist())
modes_selectionnes = st.sidebar.multiselect("Mode d'entretien", liste_modes, default=liste_modes)

liste_mois = sorted(df_entretiens["mois"].dropna().astype(int).unique().tolist())
mois_selectionnes = st.sidebar.multiselect(
    "Mois",
    liste_mois,
    default=liste_mois,
    format_func=lambda numero_mois: MOIS_LABELS.get(numero_mois, str(numero_mois)),
)

# Application des filtres sur les DataFrames
df_entretiens_filtres = df_entretiens.copy()
if len(df_entretiens_filtres) > 0:
    if annees_selectionnees:
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["annee"].isin(annees_selectionnees)]

    if bilan_selectionne == "Quartiers Prioritaires (QPV)":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["est_qpv"] == 1]
    elif bilan_selectionne == "Jeunes (-25 ans)":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["code_age"].isin(["1", "2"])]
    elif bilan_selectionne == "Public CAF (Familles avec enfant(s))":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["nb_enfants_charge"].fillna(0) >= 1]
    elif bilan_selectionne == "Ville de Vannes":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["commune"] == "Vannes"]
    elif bilan_selectionne == "Permanences PJ AQTA":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["lieu_permanence"] == "PJ AQTA"]
    elif bilan_selectionne == "Territoire AQTA (Habitants)":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["epci"].astype(str).str.contains("AQTA", na=False)]
    elif bilan_selectionne == "Permanences PJ Questembert":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["lieu_permanence"] == "PJ Questembert"]
    elif bilan_selectionne == "Territoire Questembert Communauté":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["epci"].astype(str).str.contains("Questembert", na=False)]

    if epci_selectionne != "Tous":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["epci"] == epci_selectionne]
    if lieu_selectionne != "Tous":
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["lieu_permanence"] == lieu_selectionne]
    if modes_selectionnes:
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["mode"].isin(modes_selectionnes)]
    if mois_selectionnes:
        df_entretiens_filtres = df_entretiens_filtres[df_entretiens_filtres["mois"].isin(mois_selectionnes)]

ids_entretiens_filtres = set(df_entretiens_filtres["id_entretien"].dropna()) if len(df_entretiens_filtres) > 0 else set()
df_demandes_filtrees = df_demandes[df_demandes["id_entretien"].isin(ids_entretiens_filtres)] if len(df_demandes) > 0 else df_demandes
df_solutions_filtrees = df_solutions[df_solutions["id_entretien"].isin(ids_entretiens_filtres)] if len(df_solutions) > 0 else df_solutions

# Navigation par onglets
onglet_dashboard, onglet_saisie, onglet_afc, onglet_export, onglet_audit = st.tabs([
    "Tableau de bord dataviz",
    "Saisie entretien",
    "Profils des appelants (AFC)",
    "Export Excel",
    f"Journal d'audit ETL ({len(df_anomalies)})",
])

# --- ONGLET 1 : TABLEAU DE BORD ---
with onglet_dashboard:
    nb_entretiens = len(df_entretiens_filtres)
    nb_demandes = len(df_demandes_filtrees)
    nb_solutions = len(df_solutions_filtrees)
    ratio_demandes = (nb_demandes / nb_entretiens) if nb_entretiens > 0 else 0
    ratio_solutions = (nb_solutions / nb_entretiens) if nb_entretiens > 0 else 0
    part_femmes = (df_entretiens_filtres["sexe"].eq("Femme").mean() * 100) if nb_entretiens > 0 else 0
    part_hommes = (df_entretiens_filtres["sexe"].eq("Homme").mean() * 100) if nb_entretiens > 0 else 0
    part_qpv = (df_entretiens_filtres["est_qpv"].eq(1).mean() * 100) if nb_entretiens > 0 else 0
    part_total = (nb_entretiens / len(df_entretiens) * 100) if len(df_entretiens) > 0 else 0

    col_kpi1, col_kpi2, col_kpi3, col_kpi4, col_kpi5 = st.columns(5)
    col_kpi1.metric("Entretiens qualifiés", f"{nb_entretiens:,}".replace(",", " "), f"{part_total:.1f}% du total")
    col_kpi2.metric("Demandes enregistrées", f"{nb_demandes:,}".replace(",", " "), f"{ratio_demandes:.2f} dem. / entretien")
    col_kpi3.metric("Solutions apportées", f"{nb_solutions:,}".replace(",", " "), f"{ratio_solutions:.2f} sol. / entretien")
    col_kpi4.metric("Répartition F / H", f"{part_femmes:.1f} % F", f"{part_hommes:.1f} % H", delta_color="off")
    col_kpi5.metric("Public résidant en QPV", f"{part_qpv:.1f} %", f"{int(df_entretiens_filtres['est_qpv'].sum()) if nb_entretiens > 0 else 0} entretiens")

    st.divider()

    if nb_entretiens > 0:
        col_gauche, col_droite = st.columns(2)
        with col_gauche:
            st.subheader("Évolution mensuelle des entretiens")
            evolution_mensuelle = (
                df_entretiens_filtres.groupby(["mois", "mois_label", "mode"], as_index=False)
                .size()
                .rename(columns={"size": "Entretiens"})
            )
            fig_mois = px.bar(
                evolution_mensuelle, x="mois_label", y="Entretiens", color="mode", barmode="stack",
                color_discrete_sequence=px.colors.qualitative.Set2,
                labels={"mois_label": "Mois", "mode": "Mode"},
            )
            fig_mois.update_layout(height=360, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_mois, use_container_width=True)

        with col_droite:
            st.subheader("Répartition par domaine de droit")
            comptage_domaines = (
                df_demandes_filtrees.groupby("libelle_domaine", as_index=False)
                .size()
                .rename(columns={"size": "Demandes"})
                .sort_values("Demandes")
            )
            fig_domaines = px.bar(
                comptage_domaines, x="Demandes", y="libelle_domaine", orientation="h",
                text="Demandes", color="Demandes", color_continuous_scale="Blues",
                labels={"libelle_domaine": ""},
            )
            fig_domaines.update_layout(height=360, showlegend=False, coloraxis_showscale=False, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_domaines, use_container_width=True)

        col_socio, col_territoire = st.columns(2)
        with col_socio:
            st.subheader("Profil sociodémographique (Âge et Ressources)")
            sous_col_age, sous_col_ress = st.columns(2)

            comptage_ages = df_entretiens_filtres[df_entretiens_filtres["code_age"] != "nc"].groupby("age", as_index=False).size()
            fig_ages = px.pie(
                comptage_ages, names="age", values="size", hole=0.45,
                title="Tranches d'âge", color_discrete_sequence=px.colors.qualitative.Pastel,
            )
            fig_ages.update_layout(height=320, margin=dict(l=5, r=5, t=35, b=5), legend=dict(orientation="h", y=-0.2))
            sous_col_age.plotly_chart(fig_ages, use_container_width=True)

            comptage_ressources = (
                df_entretiens_filtres[df_entretiens_filtres["code_ressource"] != "11"]
                .groupby("ressource", as_index=False)
                .size()
                .sort_values("size")
                .tail(7)
            )
            fig_ressources = px.bar(
                comptage_ressources, x="size", y="ressource", orientation="h",
                title="Principales ressources", labels={"size": "Usagers", "ressource": ""},
            )
            fig_ressources.update_traces(marker_color="#2B547E")
            fig_ressources.update_layout(height=320, margin=dict(l=5, r=5, t=35, b=5))
            sous_col_ress.plotly_chart(fig_ressources, use_container_width=True)

        with col_territoire:
            st.subheader("Origine territoriale (EPCI et Quartiers QPV)")
            comptage_epci = (
                df_entretiens_filtres.groupby("epci", as_index=False)
                .size()
                .rename(columns={"size": "Entretiens"})
                .sort_values("Entretiens")
            )
            fig_epci = px.bar(
                comptage_epci, x="Entretiens", y="epci", orientation="h",
                text="Entretiens", labels={"epci": ""},
            )
            fig_epci.update_traces(marker_color="#3B7A57")
            fig_epci.update_layout(height=320, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_epci, use_container_width=True)

        st.subheader("Exploration détaillée : Natures de demandes et Solutions apportées")
        col_detail_dem, col_detail_sol = st.columns(2)
        with col_detail_dem:
            liste_domaines = ["Tous les domaines"] + sorted(df_demandes_filtrees["libelle_domaine"].dropna().unique().tolist())
            domaine_filtre = st.selectbox("Filtrer les sous-demandes par domaine :", liste_domaines)
            demandes_detail = df_demandes_filtrees if domaine_filtre == "Tous les domaines" else df_demandes_filtrees[df_demandes_filtrees["libelle_domaine"] == domaine_filtre]
            top_natures = (
                demandes_detail.groupby("libelle_demande", as_index=False)
                .size()
                .rename(columns={"size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
                .head(10)
            )
            st.dataframe(top_natures, use_container_width=True, hide_index=True)

        with col_detail_sol:
            top_solutions = (
                df_solutions_filtrees.groupby(["libelle_cat_reponse", "libelle_reponse"], as_index=False)
                .size()
                .rename(columns={"libelle_cat_reponse": "Catégorie", "libelle_reponse": "Solution / Orientation", "size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
                .head(10)
            )
            st.dataframe(top_solutions, use_container_width=True, hide_index=True)
    else:
        st.info("Aucune donnée disponible pour la sélection en cours.")

# --- ONGLET 2 : SAISIE ENTRETIEN ---
with onglet_saisie:
    st.subheader("Enregistrer un nouvel entretien")
    modalites = metabase["modalites"]
    enfant_min, enfant_max = metabase["plage_enfants"]

    ref_modes = modalites.get(("ENTRETIEN", 3), {})
    ref_durees = modalites.get(("ENTRETIEN", 4), {})
    ref_sexes = modalites.get(("ENTRETIEN", 5), {})
    ref_ages = modalites.get(("ENTRETIEN", 6), {})
    ref_vient_pour = modalites.get(("ENTRETIEN", 7), {})
    ref_situation_fam = modalites.get(("ENTRETIEN", 8), {})
    ref_modele_fam = modalites.get(("ENTRETIEN", 10), {})
    ref_professions = modalites.get(("ENTRETIEN", 11), {})
    ref_ressources = modalites.get(("ENTRETIEN", 12), {})
    ref_origines = modalites.get(("ENTRETIEN", 13), {})
    ref_demandes = modalites.get(("DEMANDE", 3), {})
    ref_solutions = modalites.get(("SOLUTION", 3), {})

    liste_communes = metabase["listes_chaines"].get(("ENTRETIEN", 14), ["Vannes"])
    liste_partenaires = metabase["listes_chaines"].get(("ENTRETIEN", 15), ["Néant"])

    # Pré-sélection de la commune par défaut définie dans VARIABLE.defval (Vannes)
    pos_commune_defaut = metabase["valeurs_defaut"].get(("ENTRETIEN", 14))
    lib_commune_defaut = metabase["chaines_par_pos"].get(("ENTRETIEN", 14), {}).get(pos_commune_defaut, "Vannes")
    index_commune_defaut = liste_communes.index(lib_commune_defaut) if lib_commune_defaut in liste_communes else 0

    with st.form("form_nouvel_entretien", clear_on_submit=True):
        st.markdown("**1. Rubrique Entretien et Partenaire**")
        col1, col2, col3, col4 = st.columns(4)
        saisie_date = col1.date_input("Date de l'entretien", value=date.today())
        saisie_mode = col2.selectbox("Mode d'entretien *", list(ref_modes.keys()), format_func=lambda code: f"{code} - {ref_modes[code]}")
        saisie_duree = col3.selectbox("Durée", list(ref_durees.keys()), format_func=lambda code: f"{code} - {ref_durees[code]}")
        saisie_partenaire = col4.selectbox("Partenaire / Permanence", liste_partenaires)

        st.markdown("**2. Rubrique Usager et Résidence**")
        col_u1, col_u2, col_u3, col_u4 = st.columns(4)
        saisie_sexe = col_u1.selectbox("Sexe / Type usager", list(ref_sexes.keys()), format_func=lambda code: f"{code} - {ref_sexes[code]}")
        options_ages = [None] + list(ref_ages.keys())
        saisie_age = col_u2.selectbox("Tranche d'âge", options_ages, index=3 if len(options_ages) > 3 else 0, format_func=lambda code: "Non renseigné" if code is None else f"{code} - {ref_ages[code]}")
        options_vient_pour = [None] + list(ref_vient_pour.keys())
        saisie_vient_pour = col_u3.selectbox("Vient pour", options_vient_pour, index=1 if len(options_vient_pour) > 1 else 0, format_func=lambda code: "Non renseigné" if code is None else f"{code} - {ref_vient_pour[code]}")
        saisie_commune = col_u4.selectbox("Commune ou Quartier QPV", liste_communes, index=index_commune_defaut)

        col_u5, col_u6, col_u7, col_u8 = st.columns(4)
        saisie_sit_fam = col_u5.selectbox("Situation familiale", list(ref_situation_fam.keys()), format_func=lambda code: f"{code} - {ref_situation_fam[code]}")
        saisie_enfants = col_u6.number_input(f"Nombre d'enfants à charge ({enfant_min} à {enfant_max})", min_value=enfant_min, max_value=enfant_max, value=0, step=1)
        options_modele_fam = [None] + list(ref_modele_fam.keys())
        saisie_modele_fam = col_u7.selectbox("Modèle familial", options_modele_fam, format_func=lambda code: "Non applicable / Sans enfant" if code is None else f"{code} - {ref_modele_fam[code]}")
        saisie_profession = col_u8.selectbox("Profession", list(ref_professions.keys()), index=5 if len(ref_professions) > 5 else 0, format_func=lambda code: f"{code} - {ref_professions[code]}")

        col_u9, col_u10 = st.columns(2)
        saisie_ressource = col_u9.selectbox("Ressource principale", list(ref_ressources.keys()), format_func=lambda code: f"{code} - {ref_ressources[code]}")
        options_origines = [None] + list(ref_origines.keys())
        saisie_origine = col_u10.selectbox("Repérage du dispositif (Origine)", options_origines, index=1 if len(options_origines) > 1 else 0, format_func=lambda code: "Non renseigné" if code is None else f"{code} - {ref_origines[code]}")

        st.markdown("**3. Rubriques Demande et Solution**")
        col_dem, col_sol = st.columns(2)
        demande_defaut = ["1b"] if "1b" in ref_demandes else list(ref_demandes.keys())[:1]
        solution_defaut = ["1"] if "1" in ref_solutions else list(ref_solutions.keys())[:1]
        saisie_demandes = col_dem.multiselect("Demande(s) par ordre de priorité *", list(ref_demandes.keys()), default=demande_defaut, format_func=lambda code: f"{code} - {ref_demandes[code]}")
        saisie_solutions = col_sol.multiselect("Solution(s) / Orientation(s) apportée(s) *", list(ref_solutions.keys()), default=solution_defaut, format_func=lambda code: f"{code} - {ref_solutions[code]}")

        if st.form_submit_button("Enregistrer l'entretien", type="primary"):
            if not saisie_demandes or not saisie_solutions:
                st.error("Veuillez sélectionner au moins une demande et une solution.")
            else:
                db = UniversalDB(URL_BDD)
                nouvel_id = db.insert_returning_id(
                    """
                    INSERT INTO entretien (
                        date_ent, mode, duree, sexe, age, vient_pr,
                        sit_fam, enfant, modele_fam, profession, ress,
                        origine, commune, partenaire
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING num
                    """,
                    (
                        saisie_date.isoformat(),
                        int(saisie_mode),
                        int(saisie_duree),
                        int(saisie_sexe),
                        int(saisie_age) if saisie_age is not None else None,
                        int(saisie_vient_pour) if saisie_vient_pour is not None else None,
                        saisie_sit_fam,
                        int(saisie_enfants),
                        int(saisie_modele_fam) if saisie_modele_fam is not None else None,
                        int(saisie_profession),
                        int(saisie_ressource),
                        saisie_origine,
                        saisie_commune,
                        saisie_partenaire,
                    ),
                )
                id_entretien_cree = int(nouvel_id)
                db.bulk_insert("demande", ["num", "pos", "nature"], [(id_entretien_cree, ordre, code) for ordre, code in enumerate(saisie_demandes, 1)])
                db.bulk_insert("solution", ["num", "pos", "nature"], [(id_entretien_cree, ordre, code) for ordre, code in enumerate(saisie_solutions, 1)])
                db.commit()
                db.close()

                # On vide le cache pour rafraîchir immédiatement le tableau de bord
                st.cache_data.clear()
                st.success(f"Entretien n°{id_entretien_cree} enregistré en base.")
                st.rerun()

# On mémorise la fiche créée pour pouvoir l'imprimer ou l'exporter en Excel
                st.session_state["derniere_fiche"] = {
                    "N° entretien": id_entretien_cree,
                    "Date": saisie_date.strftime("%d/%m/%Y"),
                    "Mode d'entretien": f"{saisie_mode} - {ref_modes.get(saisie_mode, '')}",
                    "Durée": f"{saisie_duree} - {ref_durees.get(saisie_duree, '')}",
                    "Partenaire / Permanence": saisie_partenaire,
                    "Sexe / Type usager": f"{saisie_sexe} - {ref_sexes.get(saisie_sexe, '')}",
                    "Tranche d'âge": "Non renseigné" if saisie_age is None else f"{saisie_age} - {ref_ages.get(saisie_age, '')}",
                    "Vient pour": "Non renseigné" if saisie_vient_pour is None else f"{saisie_vient_pour} - {ref_vient_pour.get(saisie_vient_pour, '')}",
                    "Commune / Quartier": saisie_commune,
                    "Situation familiale": f"{saisie_sit_fam} - {ref_situation_fam.get(saisie_sit_fam, '')}",
                    "Enfants à charge": int(saisie_enfants),
                    "Modèle familial": "Non applicable" if saisie_modele_fam is None else f"{saisie_modele_fam} - {ref_modele_fam.get(saisie_modele_fam, '')}",
                    "Profession": f"{saisie_profession} - {ref_professions.get(saisie_profession, '')}",
                    "Ressource principale": f"{saisie_ressource} - {ref_ressources.get(saisie_ressource, '')}",
                    "Origine du contact": "Non renseigné" if saisie_origine is None else f"{saisie_origine} - {ref_origines.get(saisie_origine, '')}",
                    "Demande(s)": " | ".join(f"{c} - {ref_demandes.get(c, '')}" for c in saisie_demandes),
                    "Solution(s)": " | ".join(f"{c} - {ref_solutions.get(c, '')}" for c in saisie_solutions),
                }

                # On vide le cache pour rafraîchir immédiatement le tableau de bord
                st.cache_data.clear()
                st.rerun()

    # Affichage de la dernière fiche enregistrée avec export Excel et impression
    if "derniere_fiche" in st.session_state:
        fiche = st.session_state["derniere_fiche"]
        num_fiche = fiche["N° entretien"]
        st.success(f"Entretien n°{num_fiche} enregistré en base.")

        df_fiche = pd.DataFrame(list(fiche.items()), columns=["Champ", "Valeur"])
        with st.expander(f"Aperçu de la fiche n°{num_fiche}", expanded=True):
            st.dataframe(df_fiche, use_container_width=True, hide_index=True)

            # Génération du fichier Excel individuel
            buffer_fiche = io.BytesIO()
            with pd.ExcelWriter(buffer_fiche, engine="openpyxl") as writer:
                df_fiche.to_excel(writer, sheet_name=f"Fiche_{num_fiche}", index=False)

            col_btn_xlsx, col_btn_print = st.columns(2)
            with col_btn_xlsx:
                st.download_button(
                    label="Enregistrer la fiche en Excel (.xlsx)",
                    data=buffer_fiche.getvalue(),
                    file_name=f"Fiche_Entretien_{num_fiche}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    type="primary",
                    use_container_width=True,
                )

            with col_btn_print:
                lignes_html = "".join(
                    f"<tr><th style='text-align:left;padding:6px 10px;border:1px solid #CBD5E1;background:#F8FAFC;width:35%;'>{champ}</th>"
                    f"<td style='padding:6px 10px;border:1px solid #CBD5E1;'>{valeur}</td></tr>"
                    for champ, valeur in fiche.items()
                )
                html_impression = f"""
                <button onclick="imprimerFiche()" style="
                    width:100%; height:38px; background:#1E3A5F; color:white; border:none;
                    border-radius:8px; font-size:14px; font-weight:500; cursor:pointer;
                    font-family:sans-serif;">
                    Imprimer la fiche (ou PDF)
                </button>
                <script>
                function imprimerFiche() {{
                    const fenetre = window.open('', '_blank', 'width=800,height=900');
                    fenetre.document.write(`
                        <html><head><title>Fiche Entretien n°{num_fiche}</title></head>
                        <body style="font-family:Arial,sans-serif;padding:24px;color:#1E293B;">
                            <h2 style="color:#1E3A5F;margin-bottom:4px;">Maison du Droit de Vannes — Point Justice</h2>
                            <p style="margin-top:0;color:#475569;">Fiche récapitulative d'entretien n°{num_fiche}</p>
                            <table style="width:100%;border-collapse:collapse;font-size:13px;">{lignes_html}</table>
                        </body></html>
                    `);
                    fenetre.document.close();
                    fenetre.focus();
                    fenetre.print();
                }}
                </script>
                """
                components.html(html_impression, height=45)
                
# --- ONGLET 3 : ANALYSE FACTORIELLE DES CORRESPONDANCES (AFC) ---
with onglet_afc:
    st.subheader("Analyse Factorielle des Correspondances (AFC) : Profils des appelants")
    variables_profil = {
        "age": "Tranche d'âge de l'usager",
        "ressource": "Type de ressource principale",
        "profession": "Catégorie socioprofessionnelle",
        "epci": "Territoire (EPCI / Agglomération)",
    }
    variable_choisie = st.selectbox(
        "Variable de profil à croiser avec les Domaines de droit :",
        list(variables_profil.keys()),
        format_func=lambda cle: variables_profil[cle],
    )

    if len(df_entretiens_filtres) > 0 and len(df_demandes_filtrees) > 0:
        df_croisement = df_demandes_filtrees.merge(df_entretiens_filtres[["id_entretien", variable_choisie]], on="id_entretien")
        df_croisement = df_croisement[df_croisement[variable_choisie] != "Non renseigné"].dropna()
        tableau_contingence = pd.crosstab(df_croisement[variable_choisie], df_croisement["libelle_domaine"])

        if tableau_contingence.shape[0] >= 3 and tableau_contingence.shape[1] >= 3:
            # 1. Matrice des fréquences relatives et marges lignes / colonnes
            matrice_freq = tableau_contingence.values / tableau_contingence.values.sum()
            marge_lignes = matrice_freq.sum(axis=1, keepdims=True)
            marge_colonnes = matrice_freq.sum(axis=0, keepdims=True)

            # 2. Matrice des écarts à l'indépendance et décomposition SVD
            matrice_ecarts = (matrice_freq - marge_lignes @ marge_colonnes) / np.sqrt(marge_lignes @ marge_colonnes)
            U, valeurs_singulieres, Vt = np.linalg.svd(matrice_ecarts, full_matrices=False)
            inertie_axes = (valeurs_singulieres ** 2) / (valeurs_singulieres ** 2).sum() * 100

            # 3. Coordonnées factorielles sur le premier plan (Axes 1 et 2)
            coord_lignes = (U[:, :2] * valeurs_singulieres[:2]) / np.sqrt(marge_lignes)
            coord_colonnes = (Vt[:2, :].T * valeurs_singulieres[:2]) / np.sqrt(marge_colonnes.T)

            fig_afc = go.Figure()
            fig_afc.add_trace(go.Scatter(
                x=coord_lignes[:, 0], y=coord_lignes[:, 1],
                mode="markers+text", text=tableau_contingence.index.tolist(), textposition="top center",
                marker=dict(size=12, color="#1E3A5F", symbol="circle"), name="Profils usagers",
            ))
            fig_afc.add_trace(go.Scatter(
                x=coord_colonnes[:, 0], y=coord_colonnes[:, 1],
                mode="markers+text", text=tableau_contingence.columns.tolist(), textposition="bottom center",
                marker=dict(size=12, color="#D9534F", symbol="diamond"), name="Domaines de droit",
            ))
            fig_afc.add_hline(y=0, line_dash="dash", line_color="grey", opacity=0.5)
            fig_afc.add_vline(x=0, line_dash="dash", line_color="grey", opacity=0.5)
            fig_afc.update_layout(
                title=f"Plan factoriel AFC (Axes 1 et 2 = {inertie_axes[0] + inertie_axes[1]:.1f}% de l'inertie totale)",
                xaxis_title=f"Axe 1 ({inertie_axes[0]:.1f}%)",
                yaxis_title=f"Axe 2 ({inertie_axes[1]:.1f}%)",
                height=520,
            )
            st.plotly_chart(fig_afc, use_container_width=True)

            with st.expander("Voir le tableau de contingence croisé (effectifs)"):
                st.dataframe(tableau_contingence, use_container_width=True)
        else:
            st.warning("Pas assez de modalités après filtrage pour calculer le plan factoriel.")
    else:
        st.info("Aucune donnée disponible pour calculer l'AFC.")

# --- ONGLET 4 : EXPORT EXCEL ---
with onglet_export:
    st.subheader("Export Excel (.xlsx) des données et synthèses")
    fichier_excel_memoire = io.BytesIO()
    with pd.ExcelWriter(fichier_excel_memoire, engine="openpyxl") as writer:
        df_entretiens_filtres.to_excel(writer, sheet_name="Entretiens", index=False)
        df_demandes_filtrees.to_excel(writer, sheet_name="Demandes", index=False)
        df_solutions_filtrees.to_excel(writer, sheet_name="Solutions", index=False)
        if len(df_demandes_filtrees) > 0:
            (
                df_demandes_filtrees.groupby("libelle_domaine", as_index=False)
                .size()
                .rename(columns={"size": "Nb_Demandes"})
                .to_excel(writer, sheet_name="Synthese_Domaines", index=False)
            )
        if len(df_entretiens_filtres) > 0:
            (
                df_entretiens_filtres.groupby(["epci", "commune"], as_index=False)
                .size()
                .rename(columns={"size": "Nb_Entretiens"})
                .to_excel(writer, sheet_name="Synthese_Territoires", index=False)
            )

    st.download_button(
        label="Télécharger l'export Excel (.xlsx)",
        data=fichier_excel_memoire.getvalue(),
        file_name="Bilan_Maison_du_Droit_Vannes.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    if len(df_entretiens_filtres) > 0:
        st.dataframe(df_entretiens_filtres.head(50), use_container_width=True, hide_index=True)

# --- ONGLET 5 : JOURNAL D'AUDIT ETL ---
with onglet_audit:
    st.subheader("Journal d'audit ETL : Valeurs atypiques détectées")
    if len(df_anomalies) > 0:
        col_synthese, col_detail = st.columns(2)
        with col_synthese:
            st.markdown("**Synthèse par champ et valeur constatée**")
            synthese_anomalies = (
                df_anomalies.groupby(["colonne", "valeur_brute", "type_anomalie"], as_index=False)
                .size()
                .rename(columns={"size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
            )
            st.dataframe(synthese_anomalies, use_container_width=True, hide_index=True)

        with col_detail:
            st.markdown("**Détail des lignes à vérifier**")
            champ_filtre = st.selectbox("Filtrer par champ :", ["Toutes"] + sorted(df_anomalies["colonne"].unique().tolist()))
            anomalies_filtrees = df_anomalies if champ_filtre == "Toutes" else df_anomalies[df_anomalies["colonne"] == champ_filtre]
            colonnes_affichees = [col for col in ["onglet", "cellule_excel", "num_fiche", "colonne", "valeur_brute", "commentaire"] if col in anomalies_filtrees.columns]
            st.dataframe(anomalies_filtrees[colonnes_affichees], use_container_width=True, hide_index=True)

        csv_anomalies = df_anomalies.to_csv(sep=";", index=False).encode("utf-8-sig")
        st.download_button(
            label="Télécharger le suivi des valeurs atypiques (.csv)",
            data=csv_anomalies,
            file_name="valeurs_atypiques_a_verifier.csv",
            mime="text/csv",
            type="primary",
        )
    else:
        st.info("Aucune valeur atypique en attente de vérification.")
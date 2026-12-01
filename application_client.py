import io
import os
from datetime import date
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from db_adapter import UniversalDB

st.set_page_config(
    page_title="Maison du Droit de Vannes — Point Justice",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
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


def get_client_db_url():
    url = ""
    try:
        if "DATABASE_URL" in st.secrets:
            url = str(st.secrets["DATABASE_URL"]).strip()
    except Exception:
        pass
    if not url:
        url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        url = "sqlite:///maison_droit.db"
    return url


CLIENT_DB_URL = get_client_db_url()


def _code_str(val):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip()
    if not s or s.lower() == "none":
        return None
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _strip_prefix(lib: str, prefix: str) -> str:
    if lib and prefix and lib.startswith(prefix) and len(lib) > len(prefix):
        return lib[len(prefix):].strip(" -:")
    return lib


def _load_all_from_db(db: UniversalDB):
    df_ent_raw = db.read_df("""
        SELECT num, date_ent, mode, duree, sexe, age, vient_pr,
               sit_fam, enfant, modele_fam, profession, ress,
               origine, commune, partenaire
        FROM entretien
        ORDER BY num
    """)
    df_dem_raw = db.read_df("SELECT num, pos, nature FROM demande")
    df_sol_raw = db.read_df("SELECT num, pos, nature FROM solution")

    df_mod = db.read_df("SELECT UPPER(tab) AS tab, pos, TRIM(code) AS code, pos_m, TRIM(lib_m) AS lib_m FROM modalite ORDER BY tab, pos, pos_m")
    df_valc = db.read_df("SELECT UPPER(tab) AS tab, pos, pos_c, TRIM(lib) AS lib FROM valeurs_c ORDER BY tab, pos, pos_c")
    df_var = db.read_df("SELECT UPPER(tab) AS tab, pos, UPPER(lib) AS lib, defval FROM variable")
    df_plage = db.read_df("SELECT UPPER(tab) AS tab, pos, val_min, val_max FROM plage")
    df_agglo = db.read_df("SELECT code_a, nom_a, acronyme FROM agglo")
    df_commune = db.read_df("SELECT code_c, nom_c, code_a FROM commune")
    df_quartier = db.read_df("SELECT code_q, nom_q, insee_iris, code_c FROM quartier")

    try:
        df_anom = db.read_df("SELECT * FROM anomalie_import ORDER BY id_anomalie")
    except Exception:
        df_anom = pd.DataFrame()

    # Dictionnaires de la métabase (MODALITE, VALEURS_C, PLAGE)
    mod_maps = {}
    for _, r in df_mod.iterrows():
        key = (str(r["tab"]), int(r["pos"]))
        mod_maps.setdefault(key, {})[str(r["code"])] = str(r["lib_m"])

    valc_lists = {}
    valc_by_posc = {}
    for _, r in df_valc.iterrows():
        key = (str(r["tab"]), int(r["pos"]))
        valc_lists.setdefault(key, []).append(str(r["lib"]))
        valc_by_posc.setdefault(key, {})[int(r["pos_c"])] = str(r["lib"])

    defval_map = {}
    for _, r in df_var.iterrows():
        if pd.notna(r["defval"]):
            defval_map[(str(r["tab"]), int(r["pos"]))] = int(r["defval"])

    plage_enfant = (0, 13)
    if len(df_plage) > 0:
        row_p = df_plage[(df_plage["tab"] == "ENTRETIEN") & (df_plage["pos"].astype(int) == 9)]
        if len(row_p) > 0:
            plage_enfant = (int(row_p.iloc[0]["val_min"]), int(row_p.iloc[0]["val_max"]))

    # Dictionnaires géographiques (AGGLO, COMMUNE, QUARTIER)
    agglo_labels = {}
    for _, r in df_agglo.iterrows():
        nom_a = str(r["nom_a"]).strip()
        acro = str(r["acronyme"]).strip() if pd.notna(r["acronyme"]) else ""
        agglo_labels[int(r["code_a"])] = f"{acro} — {nom_a}" if acro else nom_a

    commune_to_epci = {}
    code_c_to_nom = {}
    code_c_to_epci = {}
    for _, r in df_commune.iterrows():
        cc = int(r["code_c"])
        nom_c = str(r["nom_c"]).strip()
        code_c_to_nom[cc] = nom_c
        if pd.notna(r["code_a"]):
            epci_lbl = agglo_labels.get(int(r["code_a"]), "Autres communes du Morbihan (56)")
        elif nom_c.upper().startswith("HORS 56"):
            epci_lbl = "Hors Morbihan (Hors 56)"
        else:
            epci_lbl = "Autres communes du Morbihan (56)"
        commune_to_epci[nom_c] = epci_lbl
        code_c_to_epci[cc] = epci_lbl

    qpv_info = {}
    for _, r in df_quartier.iterrows():
        nom_q = str(r["nom_q"]).strip()
        cc = int(r["code_c"])
        qpv_info[nom_q] = {
            "quartier": nom_q,
            "commune_parente": code_c_to_nom.get(cc, nom_q),
            "epci": code_c_to_epci.get(cc, "Autres communes du Morbihan (56)"),
        }

    # Construction de df_ent enrichi
    if len(df_ent_raw) == 0:
        df_ent = pd.DataFrame(columns=[
            "id_entretien", "date_entretien", "annee", "mois", "mois_label",
            "nb_enfants_charge", "code_mode", "mode", "duree", "sexe", "code_age", "age",
            "vient_pour", "situation_familiale", "modele_familial", "profession",
            "code_ressource", "ressource", "code_origine", "origine",
            "commune_brute", "commune", "epci", "quartier", "est_qpv",
            "lieu_permanence", "partenaire",
        ])
    else:
        df_ent = pd.DataFrame()
        df_ent["id_entretien"] = pd.to_numeric(df_ent_raw["num"], errors="coerce").astype("Int64")
        dt_series = pd.to_datetime(df_ent_raw["date_ent"], errors="coerce")
        df_ent["date_entretien"] = dt_series.dt.strftime("%Y-%m-%d")
        df_ent["annee"] = dt_series.dt.year.astype("Int64")
        df_ent["mois"] = dt_series.dt.month.astype("Int64")
        df_ent["mois_label"] = df_ent["mois"].map(MOIS_LABELS)
        df_ent["nb_enfants_charge"] = pd.to_numeric(df_ent_raw["enfant"], errors="coerce")

        df_ent["code_mode"] = df_ent_raw["mode"].map(_code_str)
        df_ent["mode"] = df_ent["code_mode"].map(mod_maps.get(("ENTRETIEN", 3), {}))
        df_ent["duree"] = df_ent_raw["duree"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 4), {}))
        df_ent["sexe"] = df_ent_raw["sexe"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 5), {}))
        df_ent["code_age"] = df_ent_raw["age"].map(_code_str).fillna("nc")
        df_ent["age"] = df_ent["code_age"].map(mod_maps.get(("ENTRETIEN", 6), {})).fillna("Non renseigné")
        df_ent["vient_pour"] = df_ent_raw["vient_pr"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 7), {}))
        df_ent["situation_familiale"] = df_ent_raw["sit_fam"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 8), {}))
        df_ent["modele_familial"] = df_ent_raw["modele_fam"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 10), {}))
        df_ent["profession"] = df_ent_raw["profession"].map(_code_str).map(mod_maps.get(("ENTRETIEN", 11), {}))
        df_ent["code_ressource"] = df_ent_raw["ress"].map(_code_str).fillna("11")
        df_ent["ressource"] = df_ent["code_ressource"].map(mod_maps.get(("ENTRETIEN", 12), {})).fillna("Non renseigné")
        df_ent["code_origine"] = df_ent_raw["origine"].map(_code_str)
        df_ent["origine"] = df_ent["code_origine"].map(mod_maps.get(("ENTRETIEN", 13), {}))

        com_brutes = df_ent_raw["commune"].fillna("").astype(str).str.strip()
        df_ent["commune_brute"] = com_brutes.replace("", np.nan)

        def _resolve_geo(c_val):
            if not c_val:
                return None, None, None, 0
            if c_val in qpv_info:
                qi = qpv_info[c_val]
                return qi["commune_parente"], qi["epci"], qi["quartier"], 1
            if c_val in commune_to_epci:
                return c_val, commune_to_epci[c_val], None, 0
            epci_fb = "Hors Morbihan (Hors 56)" if "HORS 56" in c_val.upper() else "Autres communes du Morbihan (56)"
            return c_val, epci_fb, None, 0

        geo_tuples = [_resolve_geo(v) for v in com_brutes]
        df_ent["commune"] = [t[0] for t in geo_tuples]
        df_ent["epci"] = [t[1] for t in geo_tuples]
        df_ent["quartier"] = [t[2] for t in geo_tuples]
        df_ent["est_qpv"] = [t[3] for t in geo_tuples]

        part_s = df_ent_raw["partenaire"].fillna("Néant").astype(str).str.strip()
        df_ent["partenaire"] = part_s
        df_ent["lieu_permanence"] = np.where(
            part_s == "PJ AQTA", "PJ AQTA",
            np.where(part_s == "PJ Questembert", "PJ Questembert", "Maison du Droit Vannes"),
        )

    # Demandes enrichies
    dem_mod = mod_maps.get(("DEMANDE", 3), {})
    if len(df_dem_raw) > 0:
        df_dem = pd.DataFrame()
        df_dem["id_entretien"] = pd.to_numeric(df_dem_raw["num"], errors="coerce").astype("Int64")
        df_dem["ordre_demande"] = pd.to_numeric(df_dem_raw["pos"], errors="coerce").astype("Int64")
        df_dem["code_demande"] = df_dem_raw["nature"].map(_code_str)
        df_dem["code_domaine"] = df_dem["code_demande"].astype(str).str[0]
        df_dem["libelle_domaine"] = df_dem["code_domaine"].map(DOMAINES_DROIT).fillna("Autre")
        df_dem["libelle_demande"] = [
            _strip_prefix(dem_mod.get(c, c or ""), DOMAINES_DROIT.get(d, ""))
            for c, d in zip(df_dem["code_demande"], df_dem["code_domaine"])
        ]
    else:
        df_dem = pd.DataFrame(columns=["id_entretien", "ordre_demande", "code_demande", "code_domaine", "libelle_domaine", "libelle_demande"])

    # Solutions enrichies
    sol_mod = mod_maps.get(("SOLUTION", 3), {})
    if len(df_sol_raw) > 0:
        df_rep = pd.DataFrame()
        df_rep["id_entretien"] = pd.to_numeric(df_sol_raw["num"], errors="coerce").astype("Int64")
        df_rep["ordre_reponse"] = pd.to_numeric(df_sol_raw["pos"], errors="coerce").astype("Int64")
        df_rep["code_reponse"] = df_sol_raw["nature"].map(_code_str)
        df_rep["code_cat_reponse"] = df_rep["code_reponse"].astype(str).str[0]
        df_rep["libelle_cat_reponse"] = df_rep["code_cat_reponse"].map(CATEGORIES_SOLUTIONS).fillna("Autre")
        df_rep["libelle_reponse"] = [
            _strip_prefix(sol_mod.get(c, c or ""), CATEGORIES_SOLUTIONS.get(cat, ""))
            for c, cat in zip(df_rep["code_reponse"], df_rep["code_cat_reponse"])
        ]
    else:
        df_rep = pd.DataFrame(columns=["id_entretien", "ordre_reponse", "code_reponse", "code_cat_reponse", "libelle_cat_reponse", "libelle_reponse"])

    meta = {
        "mod_maps": mod_maps,
        "valc_lists": valc_lists,
        "valc_by_posc": valc_by_posc,
        "defval_map": defval_map,
        "plage_enfant": plage_enfant,
    }
    return df_ent, df_dem, df_rep, df_anom, meta


@st.cache_data(ttl=600)
def load_data(db_url_key):
    db = UniversalDB(db_url_key)
    result = _load_all_from_db(db)
    db.close()
    return result


try:
    df_ent, df_dem, df_rep, df_anom, meta = load_data(CLIENT_DB_URL)
except Exception as exc:
    st.error("Impossible d'accéder à la base de données pour le moment. Veuillez réessayer.")
    with st.expander("Détail technique"):
        st.code(str(exc))
    st.stop()

st.markdown("""
<div class="main-header">
    <h1>Maison du Droit de Vannes — Point Justice</h1>
    <p>Suivi des entretiens, Bilans territoriaux et financeurs, Saisie quotidienne et Analyse des profils</p>
</div>
""", unsafe_allow_html=True)

st.sidebar.header("Filtres d'analyse")
logo_path = os.path.join(os.path.dirname(__file__), "logo_maison_droit.png")
if os.path.exists(logo_path):
    st.sidebar.image(logo_path, width=210)
    st.sidebar.divider()
annees_dispo = sorted(df_ent["annee"].dropna().astype(int).unique().tolist()) if len(df_ent) > 0 else [2024]
sel_annees = st.sidebar.multiselect("Année(s)", annees_dispo, default=annees_dispo)

bilan_preset = st.sidebar.selectbox(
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

epci_options = ["Tous"] + sorted(df_ent["epci"].dropna().unique().tolist())
sel_epci = st.sidebar.selectbox("Territoire (EPCI / Agglomération)", epci_options)

lieu_options = ["Tous"] + sorted(df_ent["lieu_permanence"].dropna().unique().tolist())
sel_lieu = st.sidebar.selectbox("Lieu de permanence", lieu_options)

mode_options = sorted(df_ent["mode"].dropna().unique().tolist())
sel_modes = st.sidebar.multiselect("Mode d'entretien", mode_options, default=mode_options)

mois_options = sorted(df_ent["mois"].dropna().astype(int).unique().tolist())
sel_mois = st.sidebar.multiselect(
    "Mois",
    mois_options,
    default=mois_options,
    format_func=lambda m: MOIS_LABELS.get(m, str(m)),
)

df_f = df_ent.copy()
if len(df_f) > 0:
    if sel_annees:
        df_f = df_f[df_f["annee"].isin(sel_annees)]
    if bilan_preset == "Quartiers Prioritaires (QPV)":
        df_f = df_f[df_f["est_qpv"] == 1]
    elif bilan_preset == "Jeunes (-25 ans)":
        df_f = df_f[df_f["code_age"].isin(["1", "2"])]
    elif bilan_preset == "Public CAF (Familles avec enfant(s))":
        df_f = df_f[df_f["nb_enfants_charge"].fillna(0) >= 1]
    elif bilan_preset == "Ville de Vannes":
        df_f = df_f[df_f["commune"] == "Vannes"]
    elif bilan_preset == "Permanences PJ AQTA":
        df_f = df_f[df_f["lieu_permanence"] == "PJ AQTA"]
    elif bilan_preset == "Territoire AQTA (Habitants)":
        df_f = df_f[df_f["epci"].astype(str).str.contains("AQTA", na=False)]
    elif bilan_preset == "Permanences PJ Questembert":
        df_f = df_f[df_f["lieu_permanence"] == "PJ Questembert"]
    elif bilan_preset == "Territoire Questembert Communauté":
        df_f = df_f[df_f["epci"].astype(str).str.contains("Questembert", na=False)]

    if sel_epci != "Tous":
        df_f = df_f[df_f["epci"] == sel_epci]
    if sel_lieu != "Tous":
        df_f = df_f[df_f["lieu_permanence"] == sel_lieu]
    if sel_modes:
        df_f = df_f[df_f["mode"].isin(sel_modes)]
    if sel_mois:
        df_f = df_f[df_f["mois"].isin(sel_mois)]

ids_filtres = set(df_f["id_entretien"].dropna()) if len(df_f) > 0 else set()
dem_f = df_dem[df_dem["id_entretien"].isin(ids_filtres)] if len(df_dem) > 0 else df_dem
rep_f = df_rep[df_rep["id_entretien"].isin(ids_filtres)] if len(df_rep) > 0 else df_rep

tab_dash, tab_saisie, tab_afc, tab_export, tab_qualite = st.tabs([
    "Tableau de bord dataviz",
    "Saisie entretien",
    "Profils des appelants (AFC)",
    "Export Excel",
    f"Journal d'audit ETL ({len(df_anom)})",
])

with tab_dash:
    nb_ent = len(df_f)
    nb_dem = len(dem_f)
    ratio_dem = (nb_dem / nb_ent) if nb_ent > 0 else 0
    pct_femmes = (df_f["sexe"].eq("Femme").mean() * 100) if nb_ent > 0 else 0
    pct_qpv = (df_f["est_qpv"].eq(1).mean() * 100) if nb_ent > 0 else 0
    pct_tot = (nb_ent / len(df_ent) * 100) if len(df_ent) > 0 else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Entretiens qualifiés", f"{nb_ent:,}".replace(",", " "), f"{pct_tot:.1f}% du total")
    k2.metric("Demandes enregistrées", f"{nb_dem:,}".replace(",", " "), f"{ratio_dem:.2f} dem. / entretien")
    k3.metric("Part des femmes", f"{pct_femmes:.1f} %")
    k4.metric("Public résidant en QPV", f"{pct_qpv:.1f} %", f"{int(df_f['est_qpv'].sum()) if nb_ent > 0 else 0} entretiens")

    st.divider()

    if nb_ent > 0:
        col1, col2 = st.columns(2)
        with col1:
            st.subheader("Évolution mensuelle des entretiens")
            mensuel = (
                df_f.groupby(["mois", "mois_label", "mode"], as_index=False)
                .size()
                .rename(columns={"size": "Entretiens"})
            )
            fig_mois = px.bar(
                mensuel,
                x="mois_label",
                y="Entretiens",
                color="mode",
                barmode="stack",
                color_discrete_sequence=px.colors.qualitative.Set2,
                labels={"mois_label": "Mois", "mode": "Mode"},
            )
            fig_mois.update_layout(height=360, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_mois, use_container_width=True)

        with col2:
            st.subheader("Répartition par domaine de droit")
            dom_counts = (
                dem_f.groupby("libelle_domaine", as_index=False)
                .size()
                .rename(columns={"size": "Demandes"})
                .sort_values("Demandes", ascending=True)
            )
            fig_dom = px.bar(
                dom_counts,
                x="Demandes",
                y="libelle_domaine",
                orientation="h",
                text="Demandes",
                color="Demandes",
                color_continuous_scale="Blues",
                labels={"libelle_domaine": ""},
            )
            fig_dom.update_layout(height=360, showlegend=False, coloraxis_showscale=False, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_dom, use_container_width=True)

        col3, col4 = st.columns(2)
        with col3:
            st.subheader("Profil sociodémographique (Âge et Ressources)")
            sub_c1, sub_c2 = st.columns(2)
            age_df = df_f[df_f["code_age"] != "nc"].groupby("age", as_index=False).size()
            fig_age = px.pie(
                age_df,
                names="age",
                values="size",
                hole=0.45,
                title="Tranches d'âge",
                color_discrete_sequence=px.colors.qualitative.Pastel,
            )
            fig_age.update_layout(height=320, margin=dict(l=5, r=5, t=35, b=5), legend=dict(orientation="h", y=-0.2))
            sub_c1.plotly_chart(fig_age, use_container_width=True)

            ress_df = (
                df_f[df_f["code_ressource"] != "11"]
                .groupby("ressource", as_index=False)
                .size()
                .sort_values("size", ascending=True)
                .tail(7)
            )
            fig_ress = px.bar(
                ress_df,
                x="size",
                y="ressource",
                orientation="h",
                title="Principales ressources",
                labels={"size": "Usagers", "ressource": ""},
            )
            fig_ress.update_traces(marker_color="#2B547E")
            fig_ress.update_layout(height=320, margin=dict(l=5, r=5, t=35, b=5))
            sub_c2.plotly_chart(fig_ress, use_container_width=True)

        with col4:
            st.subheader("Origine territoriale (EPCI et Quartiers QPV)")
            epci_df = (
                df_f.groupby("epci", as_index=False)
                .size()
                .rename(columns={"size": "Entretiens"})
                .sort_values("Entretiens", ascending=True)
            )
            fig_epci = px.bar(
                epci_df,
                x="Entretiens",
                y="epci",
                orientation="h",
                text="Entretiens",
                labels={"epci": ""},
            )
            fig_epci.update_traces(marker_color="#3B7A57")
            fig_epci.update_layout(height=320, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig_epci, use_container_width=True)

        st.subheader("Exploration détaillée : Natures de demandes et Solutions apportées")
        d_col1, d_col2 = st.columns(2)
        with d_col1:
            domaines_list = ["Tous les domaines"] + sorted(dem_f["libelle_domaine"].dropna().unique().tolist())
            sel_dom_detail = st.selectbox("Filtrer les sous-demandes par domaine :", domaines_list)
            sub_dem = dem_f if sel_dom_detail == "Tous les domaines" else dem_f[dem_f["libelle_domaine"] == sel_dom_detail]
            top_nat = (
                sub_dem.groupby("libelle_demande", as_index=False)
                .size()
                .rename(columns={"size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
                .head(10)
            )
            st.dataframe(top_nat, use_container_width=True, hide_index=True)

        with d_col2:
            top_rep = (
                rep_f.groupby(["libelle_cat_reponse", "libelle_reponse"], as_index=False)
                .size()
                .rename(columns={"libelle_cat_reponse": "Catégorie", "libelle_reponse": "Solution / Orientation", "size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
                .head(10)
            )
            st.dataframe(top_rep, use_container_width=True, hide_index=True)
    else:
        st.info("Aucune donnée disponible pour la sélection en cours.")

with tab_saisie:
    st.subheader("Enregistrer un nouvel entretien (formulaire piloté par la métabase)")
    mod_maps = meta["mod_maps"]
    valc_lists = meta["valc_lists"]
    valc_by_posc = meta["valc_by_posc"]
    defval_map = meta["defval_map"]
    enft_min, enft_max = meta["plage_enfant"]

    modes_ref = mod_maps.get(("ENTRETIEN", 3), {})
    durees_ref = mod_maps.get(("ENTRETIEN", 4), {})
    sexes_ref = mod_maps.get(("ENTRETIEN", 5), {})
    ages_ref = mod_maps.get(("ENTRETIEN", 6), {})
    vp_ref = mod_maps.get(("ENTRETIEN", 7), {})
    sf_ref = mod_maps.get(("ENTRETIEN", 8), {})
    mf_ref = mod_maps.get(("ENTRETIEN", 10), {})
    prof_ref = mod_maps.get(("ENTRETIEN", 11), {})
    ress_ref = mod_maps.get(("ENTRETIEN", 12), {})
    orig_ref = mod_maps.get(("ENTRETIEN", 13), {})
    dem_ref = mod_maps.get(("DEMANDE", 3), {})
    sol_ref = mod_maps.get(("SOLUTION", 3), {})

    communes_ref = valc_lists.get(("ENTRETIEN", 14), ["Vannes"])
    partenaires_ref = valc_lists.get(("ENTRETIEN", 15), ["Néant"])

    # Commune par défaut issue de VARIABLE.defval (261 -> Vannes)
    def_com_pos = defval_map.get(("ENTRETIEN", 14))
    def_com_lib = valc_by_posc.get(("ENTRETIEN", 14), {}).get(def_com_pos, "Vannes")
    def_com_idx = communes_ref.index(def_com_lib) if def_com_lib in communes_ref else 0

    with st.form("form_nouvel_entretien", clear_on_submit=True):
        st.markdown("**1. Rubrique Entretien et Partenaire**")
        c1, c2, c3, c4 = st.columns(4)
        f_date = c1.date_input("Date de l'entretien", value=date.today())
        f_mode = c2.selectbox("Mode d'entretien *", list(modes_ref.keys()), format_func=lambda k: f"{k} - {modes_ref[k]}")
        f_duree = c3.selectbox("Durée", list(durees_ref.keys()), format_func=lambda k: f"{k} - {durees_ref[k]}")
        f_part = c4.selectbox("Partenaire / Permanence", partenaires_ref)

        st.markdown("**2. Rubrique Usager et Résidence**")
        u1, u2, u3, u4 = st.columns(4)
        f_sexe = u1.selectbox("Sexe / Type usager", list(sexes_ref.keys()), format_func=lambda k: f"{k} - {sexes_ref[k]}")
        age_keys = [None] + list(ages_ref.keys())
        f_age = u2.selectbox("Tranche d'âge", age_keys, index=3 if len(age_keys) > 3 else 0, format_func=lambda k: "Non renseigné" if k is None else f"{k} - {ages_ref[k]}")
        vp_keys = [None] + list(vp_ref.keys())
        f_vp = u3.selectbox("Vient pour", vp_keys, index=1 if len(vp_keys) > 1 else 0, format_func=lambda k: "Non renseigné" if k is None else f"{k} - {vp_ref[k]}")
        f_com = u4.selectbox("Commune ou Quartier QPV", communes_ref, index=def_com_idx)

        u5, u6, u7, u8 = st.columns(4)
        f_sf = u5.selectbox("Situation familiale", list(sf_ref.keys()), format_func=lambda k: f"{k} - {sf_ref[k]}")
        f_enfts = u6.number_input(f"Nombre d'enfants à charge ({enft_min} à {enft_max})", min_value=enft_min, max_value=enft_max, value=0, step=1)
        mf_keys = [None] + list(mf_ref.keys())
        f_mf = u7.selectbox("Modèle familial", mf_keys, format_func=lambda k: "Non applicable / Sans enfant" if k is None else f"{k} - {mf_ref[k]}")
        f_prof = u8.selectbox("Profession", list(prof_ref.keys()), index=5 if len(prof_ref) > 5 else 0, format_func=lambda k: f"{k} - {prof_ref[k]}")

        u9, u10 = st.columns(2)
        f_ress = u9.selectbox("Ressource principale", list(ress_ref.keys()), format_func=lambda k: f"{k} - {ress_ref[k]}")
        orig_keys = [None] + list(orig_ref.keys())
        f_orig = u10.selectbox("Repérage du dispositif (Origine)", orig_keys, index=1 if len(orig_keys) > 1 else 0, format_func=lambda k: "Non renseigné" if k is None else f"{k} - {orig_ref[k]}")

        st.markdown("**3. Rubriques Demande et Solution**")
        d_sel1, d_sel2 = st.columns(2)
        default_dem = ["1b"] if "1b" in dem_ref else list(dem_ref.keys())[:1]
        default_sol = ["1"] if "1" in sol_ref else list(sol_ref.keys())[:1]
        f_dems = d_sel1.multiselect(
            "Demande(s) par ordre de priorité *",
            list(dem_ref.keys()),
            default=default_dem,
            format_func=lambda k: f"{k} - {dem_ref[k]}",
        )
        f_sols = d_sel2.multiselect(
            "Solution(s) / Orientation(s) apportée(s) *",
            list(sol_ref.keys()),
            default=default_sol,
            format_func=lambda k: f"{k} - {sol_ref[k]}",
        )

        submitted = st.form_submit_button("Enregistrer l'entretien", type="primary")
        if submitted:
            if not f_dems or not f_sols:
                st.error("Veuillez sélectionner au moins une demande et une solution.")
            else:
                db = UniversalDB(CLIENT_DB_URL)
                new_num = db.insert_returning_id(
                    """
                    INSERT INTO entretien (
                        date_ent, mode, duree, sexe, age, vient_pr,
                        sit_fam, enfant, modele_fam, profession, ress,
                        origine, commune, partenaire
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING num
                    """,
                    (
                        f_date.isoformat(),
                        int(f_mode),
                        int(f_duree),
                        int(f_sexe),
                        int(f_age) if f_age is not None else None,
                        int(f_vp) if f_vp is not None else None,
                        f_sf,
                        int(f_enfts),
                        int(f_mf) if f_mf is not None else None,
                        int(f_prof),
                        int(f_ress),
                        f_orig,
                        f_com,
                        f_part,
                    ),
                )
                new_num_int = int(new_num)
                db.bulk_insert(
                    "demande",
                    ["num", "pos", "nature"],
                    [(new_num_int, idx_d, code_d) for idx_d, code_d in enumerate(f_dems, 1)],
                )
                db.bulk_insert(
                    "solution",
                    ["num", "pos", "nature"],
                    [(new_num_int, idx_s, code_s) for idx_s, code_s in enumerate(f_sols, 1)],
                )
                db.commit()
                db.close()
                st.cache_data.clear()
                st.success(f"Entretien n°{new_num_int} enregistré en base.")
                st.rerun()

with tab_afc:
    st.subheader("Analyse Factorielle des Correspondances (AFC) : Profils des appelants")
    var_profil = st.selectbox(
        "Variable de profil à croiser avec les Domaines de droit :",
        ["age", "ressource", "profession", "epci"],
        format_func=lambda x: {
            "age": "Tranche d'âge de l'usager",
            "ressource": "Type de ressource principale",
            "profession": "Catégorie socioprofessionnelle",
            "epci": "Territoire (EPCI / Agglomération)",
        }[x],
    )

    if len(df_f) > 0 and len(dem_f) > 0:
        df_merge_afc = dem_f.merge(df_f[["id_entretien", var_profil]], on="id_entretien")
        df_merge_afc = df_merge_afc[~df_merge_afc[var_profil].isin(["Non renseigné"])].dropna()

        ct = pd.crosstab(df_merge_afc[var_profil], df_merge_afc["libelle_domaine"])
        if ct.shape[0] >= 3 and ct.shape[1] >= 3:
            N = ct.values.sum()
            P = ct.values / N
            r = P.sum(axis=1, keepdims=True)
            c_vec = P.sum(axis=0, keepdims=True)
            S = (P - r @ c_vec) / np.sqrt(r @ c_vec)
            U, s_vals, Vt = np.linalg.svd(S, full_matrices=False)
            eig = s_vals ** 2
            inertia = eig / eig.sum() * 100

            row_coords = (U[:, :2] * s_vals[:2]) / np.sqrt(r)
            col_coords = (Vt[:2, :].T * s_vals[:2]) / np.sqrt(c_vec.T)

            fig_afc = go.Figure()
            fig_afc.add_trace(go.Scatter(
                x=row_coords[:, 0], y=row_coords[:, 1],
                mode="markers+text",
                text=ct.index.tolist(),
                textposition="top center",
                marker=dict(size=12, color="#1E3A5F", symbol="circle"),
                name="Profils usagers",
            ))
            fig_afc.add_trace(go.Scatter(
                x=col_coords[:, 0], y=col_coords[:, 1],
                mode="markers+text",
                text=ct.columns.tolist(),
                textposition="bottom center",
                marker=dict(size=12, color="#D9534F", symbol="diamond"),
                name="Domaines de droit",
            ))
            fig_afc.add_hline(y=0, line_dash="dash", line_color="grey", opacity=0.5)
            fig_afc.add_vline(x=0, line_dash="dash", line_color="grey", opacity=0.5)
            fig_afc.update_layout(
                title=f"Plan factoriel AFC (Axes 1 et 2 = {inertia[0]+inertia[1]:.1f}% de l'inertie totale)",
                xaxis_title=f"Axe 1 ({inertia[0]:.1f}%)",
                yaxis_title=f"Axe 2 ({inertia[1]:.1f}%)",
                height=520,
            )
            st.plotly_chart(fig_afc, use_container_width=True)

            with st.expander("Voir le tableau de contingence croisé (effectifs)"):
                st.dataframe(ct, use_container_width=True)
        else:
            st.warning("Pas assez de modalités après filtrage pour calculer le plan factoriel.")
    else:
        st.info("Aucune donnée disponible pour calculer l'AFC.")

with tab_export:
    st.subheader("Export Excel (.xlsx) des données et synthèses")
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df_f.to_excel(writer, sheet_name="Entretiens", index=False)
        dem_f.to_excel(writer, sheet_name="Demandes", index=False)
        rep_f.to_excel(writer, sheet_name="Solutions", index=False)
        if len(dem_f) > 0:
            (
                dem_f.groupby("libelle_domaine", as_index=False)
                .size()
                .rename(columns={"size": "Nb_Demandes"})
                .to_excel(writer, sheet_name="Synthese_Domaines", index=False)
            )
        if len(df_f) > 0:
            (
                df_f.groupby(["epci", "commune"], as_index=False)
                .size()
                .rename(columns={"size": "Nb_Entretiens"})
                .to_excel(writer, sheet_name="Synthese_Territoires", index=False)
            )

    st.download_button(
        label="Télécharger l'export Excel (.xlsx)",
        data=output.getvalue(),
        file_name="Bilan_Maison_du_Droit_Vannes.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    if len(df_f) > 0:
        st.dataframe(df_f.head(50), use_container_width=True, hide_index=True)

with tab_qualite:
    st.subheader("Journal d'audit ETL : Valeurs atypiques détectées")
    if len(df_anom) > 0:
        a1, a2 = st.columns(2)
        with a1:
            st.markdown("**Synthèse par champ et valeur constatée**")
            synth_a = (
                df_anom.groupby(["colonne", "valeur_brute", "type_anomalie"], as_index=False)
                .size()
                .rename(columns={"size": "Occurrences"})
                .sort_values("Occurrences", ascending=False)
            )
            st.dataframe(synth_a, use_container_width=True, hide_index=True)

        with a2:
            st.markdown("**Détail des lignes à vérifier**")
            filtre_col_a = st.selectbox("Filtrer par champ :", ["Toutes"] + sorted(df_anom["colonne"].unique().tolist()))
            sub_a = df_anom if filtre_col_a == "Toutes" else df_anom[df_anom["colonne"] == filtre_col_a]
            cols_disp = [c for c in ["onglet", "cellule_excel", "num_fiche", "colonne", "valeur_brute", "commentaire"] if c in sub_a.columns]
            st.dataframe(sub_a[cols_disp], use_container_width=True, hide_index=True)

        csv_bytes = df_anom.to_csv(sep=";", index=False).encode("utf-8-sig")
        st.download_button(
            label="Télécharger le suivi des valeurs atypiques (.csv)",
            data=csv_bytes,
            file_name="valeurs_atypiques_a_verifier.csv",
            mime="text/csv",
            type="primary",
        )
    else:
        st.info("Aucune valeur atypique en attente de vérification.")
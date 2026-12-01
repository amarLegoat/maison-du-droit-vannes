import argparse
import json
import os
import re
import sys
import unicodedata
import pandas as pd
from openpyxl.utils import get_column_letter

from db_adapter import UniversalDB, resolve_db_url

RULES_PATH = "regles_nettoyage.json"
AUDIT_XLSX_PATH = "Rapport_Qualite_ETL.xlsx"

CONTEXT_COLS = [
    'N°', 'Mode', 'Durée', 'Sexe', 'Age', 'Vient pr', 'Sit° Fam', 'Enfts',
    'Modèle fam.', 'Prof°', 'Ress. 1', 'Dem.1', 'Dem.2', 'Dem.3',
    'Sol.1', 'Sol.2', 'Sol.3', 'Origine', 'Domicile', 'Partenaire'
]

# Correspondances vers les libellés exacts de VALEURS_C (TAB='ENTRETIEN', POS=14)
QPV_MAPPING = {
    "vannes m": "Vannes Ménimur",
    "vannes ménimur": "Vannes Ménimur",
    "vannes menimur": "Vannes Ménimur",
    "ménimur": "Vannes Ménimur",
    "menimur": "Vannes Ménimur",
    "vannes k": "Vannes Kercado",
    "vannes kercado": "Vannes Kercado",
    "kercado": "Vannes Kercado",
    "vannes b": "Vannes Bourdonnaye",
    "vannes bourdonnaye": "Vannes Bourdonnaye",
    "bourdonnaye": "Vannes Bourdonnaye",
    "auray gumenen": "Auray Gumenen Goaner-Parco Pointer",
    "gumenen": "Auray Gumenen Goaner-Parco Pointer",
}

HORS_56_MAPPING = {
    "22": "HORS 56 Cotes d'Armor",
    "cotes d'armor": "HORS 56 Cotes d'Armor",
    "côtes d'armor": "HORS 56 Cotes d'Armor",
    "cotes-d'armor": "HORS 56 Cotes d'Armor",
    "côtes-d'armor": "HORS 56 Cotes d'Armor",
    "hors 56 (22)": "HORS 56 Cotes d'Armor",
    "29": "HORS 56 Finistère",
    "finistere": "HORS 56 Finistère",
    "finistère": "HORS 56 Finistère",
    "hors 56 (29)": "HORS 56 Finistère",
    "35": "HORS 56 Ille et Vilaine",
    "ille et vilaine": "HORS 56 Ille et Vilaine",
    "ille-et-vilaine": "HORS 56 Ille et Vilaine",
    "hors 56 (35)": "HORS 56 Ille et Vilaine",
    "44": "HORS 56 Loire-Atlantique",
    "loire-atlantique": "HORS 56 Loire-Atlantique",
    "loire atlantique": "HORS 56 Loire-Atlantique",
    "hors 56 (44)": "HORS 56 Loire-Atlantique",
    "hors 56": "HORS 56 Autres départements",
    "hors 56 (autre)": "HORS 56 Autres départements",
    "autres départements": "HORS 56 Autres départements",
    "autres departements": "HORS 56 Autres départements",
}

ANOMALIE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS anomalie_import (
    id_anomalie SERIAL PRIMARY KEY,
    annee INTEGER,
    onglet VARCHAR(30),
    ligne_excel INTEGER,
    cellule_excel VARCHAR(15),
    num_fiche INTEGER,
    colonne VARCHAR(50),
    valeur_brute VARCHAR(200),
    commentaire TEXT,
    type_anomalie VARCHAR(100),
    action_prise VARCHAR(200),
    statut VARCHAR(30) DEFAULT 'A_VERIFIER_CLIENT'
);
"""

ANOMALIE_TABLE_SQLITE = ANOMALIE_TABLE_PG.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")


def _norm_key(text: str) -> str:
    """Clé tolérante (minuscules, sans accents, Saint -> St) pour rapprocher les communes."""
    s = unicodedata.normalize("NFKD", text.strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"^sainte[\s\-]+", "ste-", s)
    s = re.sub(r"^saint[\s\-]+", "st-", s)
    s = re.sub(r"[\s\-']+", " ", s).strip()
    return s


def load_rules(rules_path=RULES_PATH):
    if os.path.exists(rules_path):
        with open(rules_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "normalisation_orthographe_communes": {},
        "departements_hors_56": {},
        "corrections_syntaxiques_strictes": {"demande": {}, "reponse": {}, "origine": {}},
    }


def _clean_code(val):
    """Nettoie une valeur Excel brute (ex: 1.0 -> '1', ' 2a ' -> '2a')."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    return s


def _ensure_audit_table(db: UniversalDB):
    if db.is_postgres:
        db.execute(ANOMALIE_TABLE_PG)
    else:
        db.execute(ANOMALIE_TABLE_SQLITE)
    db.commit()


def _load_metabase_referentials(db: UniversalDB):
    """Lit les codes et valeurs autorisés directement depuis la métabase de M. Dubois."""
    mod_rows = db.fetchall("SELECT UPPER(tab), pos, TRIM(code) FROM modalite")
    modalites = {}
    for tab, pos, code in mod_rows:
        modalites.setdefault((tab, int(pos)), set()).add(code)

    valc_rows = db.fetchall("SELECT UPPER(tab), pos, TRIM(lib) FROM valeurs_c")
    valeurs_c = {}
    for tab, pos, lib in valc_rows:
        valeurs_c.setdefault((tab, int(pos)), []).append(lib)

    plage_row = db.fetchone("SELECT val_min, val_max FROM plage WHERE UPPER(tab) = 'ENTRETIEN' AND pos = 9")
    enfant_min, enfant_max = (int(plage_row[0]), int(plage_row[1])) if plage_row else (0, 13)

    return modalites, valeurs_c, (enfant_min, enfant_max)


def run_etl(
    excel_source,
    db_url=None,
    supabase_key=None,
    rules_path=RULES_PATH,
    annee_cible=2024,
    mode_import="replace_year",
    export_csv_path=None,
    export_audit_path=AUDIT_XLSX_PATH,
):
    """
    Pipeline ETL adapté au MLD définitif de M. Dubois (PostgreSQL Neon / Neon HTTPS 443 / SQLite) :
    - Valide chaque champ contre la métabase (MODALITE, VALEURS_C, PLAGE).
    - Insère par lots dans ENTRETIEN, DEMANDE et SOLUTION.
    - Consigne toute anomalie sans inventer de donnée.
    """
    resolved_url = resolve_db_url(db_url)
    if export_csv_path is None:
        export_csv_path = f"anomalies_lignes_bizarres_{int(annee_cible)}.csv"

    rules = load_rules(rules_path)
    ortho_com = {k.lower(): v for k, v in rules.get("normalisation_orthographe_communes", {}).items()}
    depts_hors = {k.lower(): v for k, v in rules.get("departements_hors_56", {}).items()}
    corr_strictes = rules.get("corrections_syntaxiques_strictes", {})

    db = UniversalDB(resolved_url, supabase_key=supabase_key)
    if db.is_https_supabase:
        raise RuntimeError(
            "Ce pipeline cible désormais PostgreSQL direct (Neon) ou SQLite avec le schéma définitif. "
            "Renseignez DATABASE_URL = 'postgresql://...' dans .streamlit/secrets.toml."
        )

    _ensure_audit_table(db)
    modalites, valeurs_c, (enfant_min, enfant_max) = _load_metabase_referentials(db)

    valid_modes = modalites.get(("ENTRETIEN", 3), set())
    valid_durees = modalites.get(("ENTRETIEN", 4), set())
    valid_sexes = modalites.get(("ENTRETIEN", 5), set())
    valid_ages = modalites.get(("ENTRETIEN", 6), set())
    valid_vp = modalites.get(("ENTRETIEN", 7), set())
    valid_sf = modalites.get(("ENTRETIEN", 8), set())
    valid_mf = modalites.get(("ENTRETIEN", 10), set())
    valid_prof = modalites.get(("ENTRETIEN", 11), set())
    valid_ress = modalites.get(("ENTRETIEN", 12), set())
    valid_origs = modalites.get(("ENTRETIEN", 13), set())
    valid_dems = modalites.get(("DEMANDE", 3), set())
    valid_sols = modalites.get(("SOLUTION", 3), set())

    communes_list = valeurs_c.get(("ENTRETIEN", 14), [])
    communes_exact = {c.lower(): c for c in communes_list}
    communes_fuzzy = {_norm_key(c): c for c in communes_list}

    if mode_import == "replace_year":
        if db.is_postgres:
            db.execute("DELETE FROM demande WHERE num IN (SELECT num FROM entretien WHERE EXTRACT(YEAR FROM date_ent) = ?)", (int(annee_cible),))
            db.execute("DELETE FROM solution WHERE num IN (SELECT num FROM entretien WHERE EXTRACT(YEAR FROM date_ent) = ?)", (int(annee_cible),))
            db.execute("DELETE FROM entretien WHERE EXTRACT(YEAR FROM date_ent) = ?", (int(annee_cible),))
        else:
            yr_str = str(int(annee_cible))
            db.execute("DELETE FROM demande WHERE num IN (SELECT num FROM entretien WHERE strftime('%Y', date_ent) = ?)", (yr_str,))
            db.execute("DELETE FROM solution WHERE num IN (SELECT num FROM entretien WHERE strftime('%Y', date_ent) = ?)", (yr_str,))
            db.execute("DELETE FROM entretien WHERE strftime('%Y', date_ent) = ?", (yr_str,))
        db.execute("DELETE FROM anomalie_import WHERE annee = ?", (int(annee_cible),))
        db.commit()
    elif mode_import == "reset_all":
        db.execute("DELETE FROM demande")
        db.execute("DELETE FROM solution")
        db.execute("DELETE FROM entretien")
        db.execute("DELETE FROM anomalie_import")
        if db.is_postgres:
            db.execute("SELECT setval(pg_get_serial_sequence('entretien', 'num'), 1, false)")
        db.commit()

    xls = pd.ExcelFile(excel_source)
    month_sheets = ['Jan', 'Fev', 'Mar', 'Avr', 'Mai', 'Juin', 'Juil', 'Aoû', 'Sep', 'Oct', 'Nov', 'Déc']
    available_months = [(idx, s) for idx, s in enumerate(month_sheets, 1) if s in xls.sheet_names]

    if not available_months:
        db.close()
        raise ValueError("Aucun onglet mensuel ('Jan' à 'Déc') trouvé dans le classeur Excel.")

    anomalies_db_rows = []
    anomalies_csv_rows = []
    normalisations_log = []

    entretiens_batch = []
    demandes_per_ent = []
    solutions_per_ent = []

    seen_nums = set()

    def resolve_commune(dom_raw, sheet, excel_row, log_anom):
        if not dom_raw:
            log_anom("Domicile", "", "Commune manquante", "Stocké NULL (non deviné)")
            return None

        key_low = dom_raw.lower()
        if key_low in QPV_MAPPING:
            target = QPV_MAPPING[key_low]
            if target != dom_raw:
                normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Domicile", "avant": dom_raw, "apres": target})
            return target

        if key_low in HORS_56_MAPPING:
            target = HORS_56_MAPPING[key_low]
            normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Domicile", "avant": dom_raw, "apres": target})
            return target

        if key_low in depts_hors:
            mapped_h = depts_hors[key_low].lower()
            target = HORS_56_MAPPING.get(mapped_h, "HORS 56 Autres départements")
            normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Domicile", "avant": dom_raw, "apres": target})
            return target

        candidate = ortho_com.get(key_low, dom_raw)
        if candidate.lower() in communes_exact:
            target = communes_exact[candidate.lower()]
            if target != dom_raw:
                normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Domicile", "avant": dom_raw, "apres": target})
            return target

        nk = _norm_key(candidate)
        if nk in communes_fuzzy:
            target = communes_fuzzy[nk]
            if target != dom_raw:
                normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Domicile", "avant": dom_raw, "apres": target})
            return target

        log_anom("Domicile", dom_raw, "Commune absente de VALEURS_C (référentiel MLD)", "Conservé tel quel pour audit client")
        return dom_raw[:50]

    for mois_idx, sheet in available_months:
        df = pd.read_excel(xls, sheet_name=sheet)
        if 'N°' not in df.columns:
            continue

        col_letters = {
            col_name: get_column_letter(col_i + 1)
            for col_i, col_name in enumerate(df.columns)
        }
        df['N_num'] = pd.to_numeric(df['N°'], errors='coerce')

        for idx, row in df[df['N_num'].notna()].iterrows():
            excel_row = int(idx) + 2
            num_fiche = int(row['N_num'])

            def log_anom(col, val_brute, type_a, action):
                col_let = col_letters.get(col, "?")
                cell_ref = f"{col_let}{excel_row}" if col_let != "?" else f"L{excel_row}"
                val_str = "VIDE" if (val_brute is None or (isinstance(val_brute, float) and pd.isna(val_brute)) or str(val_brute).strip() == "") else str(val_brute)
                commentaire = (
                    f"Problème détecté dans l'onglet '{sheet}', ligne {excel_row}, cellule {cell_ref} "
                    f"(colonne '{col}', fiche N°{num_fiche}) : valeur '{val_str}' — {type_a}."
                )
                anomalies_db_rows.append((
                    int(annee_cible), sheet, excel_row, cell_ref, num_fiche,
                    col, val_str, commentaire, type_a, action, "A_VERIFIER_CLIENT"
                ))
                csv_entry = {
                    "ID_Anomalie": len(anomalies_csv_rows) + 1,
                    "Onglet_Mois": sheet,
                    "Ligne_Excel": excel_row,
                    "Cellule_Excel": cell_ref,
                    "Num_Fiche": num_fiche,
                    "Colonne_En_Erreur": col,
                    "Valeur_Bizarre": val_str,
                    "Commentaire": commentaire,
                    "Action_ETL_Actuelle": action,
                }
                for c_ctx in CONTEXT_COLS:
                    csv_entry[f"LigneComplexe_{c_ctx}"] = row.get(c_ctx, "")
                anomalies_csv_rows.append(csv_entry)

            if num_fiche in seen_nums:
                log_anom("N°", num_fiche, "Doublon de numéro de fiche dans l'année", "Conservé avec identifiant NUM distinct")
            seen_nums.add(num_fiche)

            # MODE (SMALLINT, 1..5)
            mode_s = _clean_code(row.get('Mode'))
            if mode_s in valid_modes:
                mode_val = int(mode_s)
            else:
                log_anom("Mode", mode_s, "Code mode manquant ou inconnu (attendu : 1 à 5)", "Stocké NULL")
                mode_val = None

            # DUREE (SMALLINT, 1..5)
            duree_s = _clean_code(row.get('Durée'))
            if not duree_s:
                duree_val = None
            elif duree_s in valid_durees:
                duree_val = int(duree_s)
            else:
                log_anom("Durée", duree_s, "Code durée inconnu (attendu : 1 à 5)", "Stocké NULL")
                duree_val = None

            # SEXE (SMALLINT, 1..4)
            sexe_s = _clean_code(row.get('Sexe'))
            if not sexe_s:
                sexe_val = None
            elif sexe_s in valid_sexes:
                sexe_val = int(sexe_s)
            else:
                log_anom("Sexe", sexe_s, "Code sexe inconnu (attendu : 1 à 4)", "Stocké NULL")
                sexe_val = None

            # AGE (SMALLINT, 1..5)
            age_s = _clean_code(row.get('Age'))
            if not age_s or age_s.lower() == 'nc':
                age_val = None
            elif age_s in valid_ages:
                age_val = int(age_s)
            else:
                log_anom("Age", age_s, "Code âge hors nomenclature (attendu : 1 à 5)", "Stocké NULL")
                age_val = None

            # VIENT_PR (SMALLINT, 1..6)
            vp_s = _clean_code(row.get('Vient pr'))
            if not vp_s or vp_s.lower() == 'nc':
                vp_val = None
            elif vp_s in valid_vp:
                vp_val = int(vp_s)
            else:
                log_anom("Vient pr", vp_s, "Code 'Vient pour' hors nomenclature (attendu : 1 à 6)", "Stocké NULL")
                vp_val = None

            # SIT_FAM (VARCHAR(2), '1'..'7')
            sf_s = _clean_code(row.get('Sit° Fam'))
            if not sf_s or sf_s.lower() == 'nc':
                sf_val = '7'
            elif sf_s in valid_sf:
                sf_val = sf_s
            else:
                log_anom("Sit° Fam", sf_s, "Code situation familiale hors nomenclature", "Affecté à '7' (Non renseigné)")
                sf_val = '7'

            # ENFANT (SMALLINT, PLAGE 0..13)
            enfts_s = _clean_code(row.get('Enfts'))
            if not enfts_s or enfts_s.lower() == 'nc':
                nb_enfts = None
            else:
                try:
                    n_e = int(float(enfts_s))
                    if enfant_min <= n_e <= enfant_max:
                        nb_enfts = n_e
                    else:
                        log_anom("Enfts", enfts_s, f"Nombre d'enfants hors plage ({enfant_min}..{enfant_max})", "Stocké NULL")
                        nb_enfts = None
                except ValueError:
                    log_anom("Enfts", enfts_s, "Valeur non numérique pour le nombre d'enfants", "Stocké NULL")
                    nb_enfts = None

            # MODELE_FAM (SMALLINT, 1..3)
            mf_s = _clean_code(row.get('Modèle fam.'))
            if not mf_s or mf_s.lower() == 'nc' or mf_s == '0':
                mf_val = None
            elif mf_s in valid_mf:
                mf_val = int(mf_s)
            else:
                log_anom("Modèle fam.", mf_s, "Code modèle familial hors nomenclature (attendu : 1 à 3)", "Stocké NULL")
                mf_val = None

            # PROFESSION (SMALLINT, 1..12)
            prof_s = _clean_code(row.get('Prof°'))
            if not prof_s or prof_s.lower() == 'nc':
                prof_val = 12
            elif prof_s in valid_prof:
                prof_val = int(prof_s)
            else:
                log_anom("Prof°", prof_s, "Code profession hors nomenclature (attendu : 1 à 12)", "Affecté à 12 (Non renseigné)")
                prof_val = 12

            # RESS (SMALLINT, 1..11)
            ress_s = _clean_code(row.get('Ress. 1'))
            if not ress_s or ress_s.lower() == 'nc':
                ress_val = 11
            elif ress_s in valid_ress:
                ress_val = int(ress_s)
            else:
                log_anom("Ress. 1", ress_s, "Code ressource hors nomenclature (attendu : 1 à 11)", "Affecté à 11 (Non renseigné)")
                ress_val = 11

            # ORIGINE (VARCHAR(2))
            orig_raw = _clean_code(row.get('Origine'))
            part_from_orig = None
            orig_val = None
            if orig_raw:
                if 'AQTA' in orig_raw.upper():
                    part_from_orig = 'PJ AQTA'
                elif 'QUEST' in orig_raw.upper():
                    part_from_orig = 'PJ Questembert'
                mapped_orig = corr_strictes.get("origine", {}).get(orig_raw, orig_raw)
                if mapped_orig != orig_raw:
                    normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": "Origine", "avant": orig_raw, "apres": mapped_orig})
                if mapped_orig in valid_origs:
                    orig_val = mapped_orig
                else:
                    log_anom("Origine", orig_raw, "Code origine absent de MODALITE", "Stocké NULL — à valider avec le client")

            # DATE_ENT & PARTENAIRE (libellés exacts de VALEURS_C pos=15)
            part_raw = _clean_code(row.get('Partenaire'))
            partenaire_val = part_from_orig or 'Néant'
            date_str = f"{int(annee_cible)}-{mois_idx:02d}-01"

            if part_raw:
                m = re.search(r'(\d{1,2})/(\d{1,2})', part_raw)
                if m:
                    j, mo = int(m.group(1)), int(m.group(2))
                    if 1 <= j <= 31 and 1 <= mo <= 12:
                        date_str = f"{int(annee_cible)}-{mo:02d}-{j:02d}"
                low_p = part_raw.lower()
                if 'aqta' in low_p:
                    partenaire_val = 'PJ AQTA'
                elif 'quest' in low_p:
                    partenaire_val = 'PJ Questembert'
                elif 'avocat mineur' in low_p:
                    partenaire_val = 'Avocat Mineur'
                elif 'avocat' in low_p:
                    partenaire_val = 'Avocat'
                elif 'conciliateur' in low_p:
                    partenaire_val = 'Conciliateur'
                elif 'notaire' in low_p:
                    partenaire_val = 'Notaire'
                elif 'défenseur' in low_p or 'defenseur' in low_p:
                    partenaire_val = 'Défenseur des Droit'
                elif 'néant' in low_p or 'neant' in low_p:
                    partenaire_val = 'Néant'
                else:
                    log_anom("Partenaire", part_raw, "Libellé partenaire absent de VALEURS_C", "Affecté à 'Néant'")

            # COMMUNE (VARCHAR(50), VALEURS_C pos=14)
            dom_raw = _clean_code(row.get('Domicile'))
            commune_val = resolve_commune(dom_raw, sheet, excel_row, log_anom)

            entretiens_batch.append((
                date_str, mode_val, duree_val, sexe_val, age_val, vp_val,
                sf_val, nb_enfts, mf_val, prof_val, ress_val, orig_val,
                commune_val, partenaire_val
            ))

            # DEMANDES (table DEMANDE : NUM, POS, NATURE)
            row_dems = []
            seen_dems = set()
            pos_d = 1
            for col_d in ('Dem.1', 'Dem.2', 'Dem.3'):
                if col_d in df.columns and pd.notna(row[col_d]):
                    d_raw = _clean_code(row[col_d])
                    d_code = corr_strictes.get("demande", {}).get(d_raw, d_raw)
                    if d_code != d_raw:
                        normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": col_d, "avant": d_raw, "apres": d_code})
                    if d_code in valid_dems:
                        if d_code not in seen_dems:
                            row_dems.append((pos_d, d_code))
                            seen_dems.add(d_code)
                            pos_d += 1
                    else:
                        log_anom(col_d, d_raw, "Code demande inconnu (absent de MODALITE)", "Non inséré — à valider avec le client")
            demandes_per_ent.append(row_dems)

            # SOLUTIONS (table SOLUTION : NUM, POS, NATURE)
            row_sols = []
            seen_sols = set()
            pos_s = 1
            for col_s in ('Sol.1', 'Sol.2', 'Sol.3'):
                if col_s in df.columns and pd.notna(row[col_s]):
                    s_raw = _clean_code(row[col_s])
                    s_code = corr_strictes.get("reponse", {}).get(s_raw, s_raw)
                    if s_code != s_raw:
                        normalisations_log.append({"onglet": sheet, "ligne": excel_row, "colonne": col_s, "avant": s_raw, "apres": s_code})
                    if s_code in valid_sols:
                        if s_code not in seen_sols:
                            row_sols.append((pos_s, s_code))
                            seen_sols.add(s_code)
                            pos_s += 1
                    else:
                        log_anom(col_s, s_raw, "Code solution inconnu (absent de MODALITE)", "Non inséré — à valider avec le client")
            solutions_per_ent.append(row_sols)

    # Insertion rapide par lots (compatible PostgreSQL 5432, Neon HTTPS 443 et SQLite)
    inserted_nums = db.bulk_insert(
        "entretien",
        ["date_ent", "mode", "duree", "sexe", "age", "vient_pr",
         "sit_fam", "enfant", "modele_fam", "profession", "ress",
         "origine", "commune", "partenaire"],
        entretiens_batch,
        returning="num",
        chunk_size=200,
    )

    demandes_batch = []
    solutions_batch = []
    for num_id, dems, sols in zip(inserted_nums, demandes_per_ent, solutions_per_ent):
        n_id = int(num_id)
        for pos_d, nature_d in dems:
            demandes_batch.append((n_id, pos_d, nature_d))
        for pos_s, nature_s in sols:
            solutions_batch.append((n_id, pos_s, nature_s))

    db.bulk_insert("demande", ["num", "pos", "nature"], demandes_batch, chunk_size=500)
    db.bulk_insert("solution", ["num", "pos", "nature"], solutions_batch, chunk_size=500)
    db.bulk_insert(
        "anomalie_import",
        ["annee", "onglet", "ligne_excel", "cellule_excel", "num_fiche",
         "colonne", "valeur_brute", "commentaire", "type_anomalie", "action_prise", "statut"],
        anomalies_db_rows,
        chunk_size=200,
    )
    db.commit()
    db.close()

    df_csv_out = pd.DataFrame(anomalies_csv_rows)
    if export_csv_path:
        df_csv_out.to_csv(export_csv_path, sep=";", index=False, encoding="utf-8-sig")

    if export_audit_path:
        with pd.ExcelWriter(export_audit_path, engine="openpyxl") as writer:
            df_csv_out.to_excel(writer, sheet_name="Anomalies_Lignes_Bizarres", index=False)
            pd.DataFrame(normalisations_log).to_excel(writer, sheet_name="Normalisations_Appliquees", index=False)

    if getattr(db, "is_neon_https", False):
        moteur_label = "Neon HTTPS SQL (Port 443 / MLD Définitif)"
    elif db.is_postgres:
        moteur_label = "PostgreSQL Direct (Neon / MLD Définitif)"
    else:
        moteur_label = "SQLite (Local / MLD Définitif)"

    return {
        "moteur_bdd": moteur_label,
        "onglets_lus": len(available_months),
        "entretiens_importes": len(entretiens_batch),
        "demandes_inserees": len(demandes_batch),
        "reponses_inserees": len(solutions_batch),
        "normalisations_deterministes": len(normalisations_log),
        "anomalies_consignees_sans_invention": len(anomalies_csv_rows),
        "fichier_csv_anomalies": export_csv_path,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline ETL MLD Définitif (PostgreSQL Neon / SQLite) — Maison du Droit de Vannes")
    parser.add_argument("excel_file", nargs="?", default="24 12 Mais.Droit STATS 2024.xlsx", help="Chemin du fichier Excel (.xlsx)")
    parser.add_argument("--db-url", default=None, help="URL PostgreSQL Neon (postgresql://...) ou sqlite:///maison_droit.db")
    parser.add_argument("--annee", type=int, default=2024, help="Année des données (défaut: 2024)")
    parser.add_argument("--mode", choices=["replace_year", "append", "reset_all"], default="reset_all", help="Mode d'import")
    parser.add_argument("--csv-anomalies", default=None, help="Chemin du CSV de sortie des anomalies")
    args = parser.parse_args()

    if not os.path.exists(args.excel_file):
        print(f"Erreur : fichier introuvable -> {args.excel_file}")
        sys.exit(1)

    rapport = run_etl(
        args.excel_file,
        db_url=args.db_url,
        annee_cible=args.annee,
        mode_import=args.mode,
        export_csv_path=args.csv_anomalies,
    )
    print("=== RAPPORT D'EXÉCUTION ETL ===")
    for k, v in rapport.items():
        print(f"  - {k}: {v}")
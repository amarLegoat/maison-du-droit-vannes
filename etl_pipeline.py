import argparse
import json
import os
import re
import sys
import unicodedata
import pandas as pd
from openpyxl.utils import get_column_letter

from db_adapter import UniversalDB, resolve_db_url

FICHIER_REGLES = "regles_nettoyage.json"
FICHIER_AUDIT_EXCEL = "Rapport_Qualite_ETL.xlsx"

COLONNES_CONTEXTE = [
    'N°', 'Mode', 'Durée', 'Sexe', 'Age', 'Vient pr', 'Sit° Fam', 'Enfts',
    'Modèle fam.', 'Prof°', 'Ress. 1', 'Dem.1', 'Dem.2', 'Dem.3',
    'Sol.1', 'Sol.2', 'Sol.3', 'Origine', 'Domicile', 'Partenaire'
]

# Correspondances exactes vers les libellés de VALEURS_C (communes / QPV / hors 56)
MAPPING_QPV = {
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

MAPPING_HORS_56 = {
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

SQL_TABLE_ANOMALIE = """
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


def normaliser_nom_commune(texte):
    """Normalise un nom de commune (sans accents, minuscules, Saint -> St) pour le rapprochement."""
    sans_accents = unicodedata.normalize("NFKD", texte.strip().lower())
    sans_accents = "".join(car for car in sans_accents if not unicodedata.combining(car))
    sans_accents = re.sub(r"^sainte[\s\-]+", "ste-", sans_accents)
    sans_accents = re.sub(r"^saint[\s\-]+", "st-", sans_accents)
    return re.sub(r"[\s\-']+", " ", sans_accents).strip()


def nettoyer_cellule(valeur):
    """Nettoie une cellule Excel brute (ex: 1.0 -> '1')."""
    if pd.isna(valeur):
        return None
    texte = str(valeur).strip()
    if not texte:
        return None
    if re.fullmatch(r"\d+\.0+", texte):
        texte = texte.split(".")[0]
    return texte


def charger_regles(chemin=FICHIER_REGLES):
    if os.path.exists(chemin):
        with open(chemin, "r", encoding="utf-8") as fichier:
            return json.load(fichier)
    return {
        "normalisation_orthographe_communes": {},
        "departements_hors_56": {},
        "corrections_syntaxiques_strictes": {"demande": {}, "reponse": {}, "origine": {}},
    }


def charger_referentiels_bdd(db):
    """Lit les codes et plages autorisés dans la métabase (MODALITE, VALEURS_C, PLAGE)."""
    modalites = {}
    for table, pos, code in db.fetchall("SELECT UPPER(tab), pos, TRIM(code) FROM modalite"):
        modalites.setdefault((table, int(pos)), set()).add(code)

    valeurs_chaines = {}
    for table, pos, libelle in db.fetchall("SELECT UPPER(tab), pos, TRIM(lib) FROM valeurs_c"):
        valeurs_chaines.setdefault((table, int(pos)), []).append(libelle)

    ligne_plage = db.fetchone("SELECT val_min, val_max FROM plage WHERE UPPER(tab) = 'ENTRETIEN' AND pos = 9")
    bornes_enfants = (int(ligne_plage[0]), int(ligne_plage[1])) if ligne_plage else (0, 13)
    return modalites, valeurs_chaines, bornes_enfants


def valider_code(valeur_brute, codes_valides, nom_colonne, message_erreur, enregistrer_anomalie,
                 valeur_defaut=None, convertir_entier=True, obligatoire=False, valeurs_vides=("nc",)):
    """Valide un code contre la métabase ; consigne une anomalie sans inventer si inconnu."""
    code = nettoyer_cellule(valeur_brute)
    if not code or (not obligatoire and code.lower() in valeurs_vides):
        if obligatoire:
            enregistrer_anomalie(nom_colonne, code, message_erreur, "Stocké NULL")
        return valeur_defaut

    if code in codes_valides:
        return int(code) if convertir_entier else code

    action = "Stocké NULL" if valeur_defaut is None else f"Affecté à {valeur_defaut} (Non renseigné)"
    enregistrer_anomalie(nom_colonne, code, message_erreur, action)
    return valeur_defaut


def extraire_codes_multiples(ligne, colonnes_excel, corrections, codes_valides, message_erreur,
                             nom_onglet, numero_ligne, log_normalisations, enregistrer_anomalie):
    """Extrait les codes ordonnés de Dem.1..Dem.3 ou Sol.1..Sol.3 sans doublon sur un même entretien."""
    resultats = []
    codes_deja_vus = set()
    position = 1

    for col in colonnes_excel:
        if col in ligne.index and pd.notna(ligne[col]):
            valeur_brute = nettoyer_cellule(ligne[col])
            code_propre = corrections.get(valeur_brute, valeur_brute)
            if code_propre != valeur_brute:
                log_normalisations.append({
                    "onglet": nom_onglet, "ligne": numero_ligne,
                    "colonne": col, "avant": valeur_brute, "apres": code_propre,
                })
            if code_propre in codes_valides:
                if code_propre not in codes_deja_vus:
                    resultats.append((position, code_propre))
                    codes_deja_vus.add(code_propre)
                    position += 1
            else:
                enregistrer_anomalie(col, valeur_brute, message_erreur, "Non inséré — à valider avec le client")
    return resultats


def run_etl(excel_source, db_url=None, rules_path=FICHIER_REGLES, annee_cible=2024,
            mode_import="replace_year", export_csv_path=None, export_audit_path=FICHIER_AUDIT_EXCEL):
    """Lit le classeur Excel annuel, contrôle chaque ligne contre la métabase et charge en base."""
    url_finale = resolve_db_url(db_url)
    if export_csv_path is None:
        export_csv_path = f"anomalies_lignes_bizarres_{int(annee_cible)}.csv"

    regles = charger_regles(rules_path)
    ortho_communes = {k.lower(): v for k, v in regles.get("normalisation_orthographe_communes", {}).items()}
    depts_hors_56 = {k.lower(): v for k, v in regles.get("departements_hors_56", {}).items()}
    corrections_strictes = regles.get("corrections_syntaxiques_strictes", {})

    db = UniversalDB(url_finale)
    sql_init = SQL_TABLE_ANOMALIE if db.is_postgres else SQL_TABLE_ANOMALIE.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    db.execute(sql_init)
    db.commit()

    modalites, valeurs_chaines, (enfant_min, enfant_max) = charger_referentiels_bdd(db)
    liste_communes_ref = valeurs_chaines.get(("ENTRETIEN", 14), [])
    communes_exactes = {c.lower(): c for c in liste_communes_ref}
    communes_normalisees = {normaliser_nom_commune(c): c for c in liste_communes_ref}

    # Nettoyage préalable selon le mode choisi
    if mode_import == "replace_year":
        if db.is_postgres:
            filtre_annee = "EXTRACT(YEAR FROM date_ent) = ?"
            param_annee = (int(annee_cible),)
        else:
            filtre_annee = "strftime('%Y', date_ent) = ?"
            param_annee = (str(int(annee_cible)),)
        db.execute(f"DELETE FROM demande WHERE num IN (SELECT num FROM entretien WHERE {filtre_annee})", param_annee)
        db.execute(f"DELETE FROM solution WHERE num IN (SELECT num FROM entretien WHERE {filtre_annee})", param_annee)
        db.execute(f"DELETE FROM entretien WHERE {filtre_annee}", param_annee)
        db.execute("DELETE FROM anomalie_import WHERE annee = ?", (int(annee_cible),))
        db.commit()
    elif mode_import == "reset_all":
        for table in ("demande", "solution", "entretien", "anomalie_import"):
            db.execute(f"DELETE FROM {table}")
        if db.is_postgres:
            db.execute("SELECT setval(pg_get_serial_sequence('entretien', 'num'), 1, false)")
        db.commit()

    classeur = pd.ExcelFile(excel_source)
    noms_onglets_mois = ['Jan', 'Fev', 'Mar', 'Avr', 'Mai', 'Juin', 'Juil', 'Aoû', 'Sep', 'Oct', 'Nov', 'Déc']
    onglets_presents = [(idx, nom) for idx, nom in enumerate(noms_onglets_mois, 1) if nom in classeur.sheet_names]
    if not onglets_presents:
        db.close()
        raise ValueError("Aucun onglet mensuel ('Jan' à 'Déc') trouvé dans le fichier Excel.")

    anomalies_pour_bdd = []
    anomalies_pour_csv = []
    log_normalisations = []
    lot_entretiens = []
    demandes_par_entretien = []
    solutions_par_entretien = []
    numeros_fiches_vus = set()

    def resoudre_commune(domicile_brut, nom_onglet, numero_ligne, enregistrer_anomalie):
        if not domicile_brut:
            enregistrer_anomalie("Domicile", "", "Commune manquante", "Stocké NULL (non deviné)")
            return None

        cle_min = domicile_brut.lower()
        commune_trouvee = None
        if cle_min in MAPPING_QPV:
            commune_trouvee = MAPPING_QPV[cle_min]
        elif cle_min in MAPPING_HORS_56:
            commune_trouvee = MAPPING_HORS_56[cle_min]
        elif cle_min in depts_hors_56:
            commune_trouvee = MAPPING_HORS_56.get(depts_hors_56[cle_min].lower(), "HORS 56 Autres départements")
        else:
            candidat = ortho_communes.get(cle_min, domicile_brut)
            if candidat.lower() in communes_exactes:
                commune_trouvee = communes_exactes[candidat.lower()]
            elif normaliser_nom_commune(candidat) in communes_normalisees:
                commune_trouvee = communes_normalisees[normaliser_nom_commune(candidat)]

        if commune_trouvee:
            if commune_trouvee != domicile_brut:
                log_normalisations.append({
                    "onglet": nom_onglet, "ligne": numero_ligne,
                    "colonne": "Domicile", "avant": domicile_brut, "apres": commune_trouvee,
                })
            return commune_trouvee

        enregistrer_anomalie("Domicile", domicile_brut, "Commune absente de VALEURS_C (référentiel MLD)", "Conservé tel quel pour audit client")
        return domicile_brut[:50]

    # Lecture onglet par onglet (de Janvier à Décembre)
    for numero_mois, nom_onglet in onglets_presents:
        df_mois = pd.read_excel(classeur, sheet_name=nom_onglet)
        if 'N°' not in df_mois.columns:
            continue

        lettres_colonnes = {col: get_column_letter(i + 1) for i, col in enumerate(df_mois.columns)}
        df_mois['numero_propre'] = pd.to_numeric(df_mois['N°'], errors='coerce')

        for idx, ligne in df_mois[df_mois['numero_propre'].notna()].iterrows():
            numero_ligne_excel = int(idx) + 2
            numero_fiche = int(ligne['numero_propre'])

            def enregistrer_anomalie(colonne, valeur_brute, type_anomalie, action):
                lettre = lettres_colonnes.get(colonne, "?")
                cellule = f"{lettre}{numero_ligne_excel}" if lettre != "?" else f"L{numero_ligne_excel}"
                val_txt = "VIDE" if (valeur_brute is None or pd.isna(valeur_brute) or str(valeur_brute).strip() == "") else str(valeur_brute)
                commentaire = (
                    f"Problème détecté dans l'onglet '{nom_onglet}', ligne {numero_ligne_excel}, cellule {cellule} "
                    f"(colonne '{colonne}', fiche N°{numero_fiche}) : valeur '{val_txt}' — {type_anomalie}."
                )
                anomalies_pour_bdd.append((
                    int(annee_cible), nom_onglet, numero_ligne_excel, cellule, numero_fiche,
                    colonne, val_txt, commentaire, type_anomalie, action, "A_VERIFIER_CLIENT",
                ))
                entree_csv = {
                    "ID_Anomalie": len(anomalies_pour_csv) + 1, "Onglet_Mois": nom_onglet,
                    "Ligne_Excel": numero_ligne_excel, "Cellule_Excel": cellule, "Num_Fiche": numero_fiche,
                    "Colonne_En_Erreur": colonne, "Valeur_Bizarre": val_txt,
                    "Commentaire": commentaire, "Action_ETL_Actuelle": action,
                }
                for col_ctx in COLONNES_CONTEXTE:
                    entree_csv[f"LigneComplexe_{col_ctx}"] = ligne.get(col_ctx, "")
                anomalies_pour_csv.append(entree_csv)

            if numero_fiche in numeros_fiches_vus:
                enregistrer_anomalie("N°", numero_fiche, "Doublon de numéro de fiche dans l'année", "Conservé avec identifiant NUM distinct")
            numeros_fiches_vus.add(numero_fiche)

            # Contrôle des variables codifiées sur la table MODALITE
            code_mode = valider_code(ligne.get('Mode'), modalites.get(("ENTRETIEN", 3), set()), "Mode", "Code mode manquant ou inconnu (attendu : 1 à 5)", enregistrer_anomalie, obligatoire=True)
            code_duree = valider_code(ligne.get('Durée'), modalites.get(("ENTRETIEN", 4), set()), "Durée", "Code durée inconnu (attendu : 1 à 5)", enregistrer_anomalie, valeurs_vides=())
            code_sexe = valider_code(ligne.get('Sexe'), modalites.get(("ENTRETIEN", 5), set()), "Sexe", "Code sexe inconnu (attendu : 1 à 4)", enregistrer_anomalie, valeurs_vides=())
            code_age = valider_code(ligne.get('Age'), modalites.get(("ENTRETIEN", 6), set()), "Age", "Code âge hors nomenclature (attendu : 1 à 5)", enregistrer_anomalie)
            code_vient_pour = valider_code(ligne.get('Vient pr'), modalites.get(("ENTRETIEN", 7), set()), "Vient pr", "Code 'Vient pour' hors nomenclature (attendu : 1 à 6)", enregistrer_anomalie)
            code_sit_fam = valider_code(ligne.get('Sit° Fam'), modalites.get(("ENTRETIEN", 8), set()), "Sit° Fam", "Code situation familiale hors nomenclature", enregistrer_anomalie, valeur_defaut='7', convertir_entier=False)
            code_modele_fam = valider_code(ligne.get('Modèle fam.'), modalites.get(("ENTRETIEN", 10), set()), "Modèle fam.", "Code modèle familial hors nomenclature (attendu : 1 à 3)", enregistrer_anomalie, valeurs_vides=("nc", "0"))
            code_profession = valider_code(ligne.get('Prof°'), modalites.get(("ENTRETIEN", 11), set()), "Prof°", "Code profession hors nomenclature (attendu : 1 à 12)", enregistrer_anomalie, valeur_defaut=12)
            code_ressource = valider_code(ligne.get('Ress. 1'), modalites.get(("ENTRETIEN", 12), set()), "Ress. 1", "Code ressource hors nomenclature (attendu : 1 à 11)", enregistrer_anomalie, valeur_defaut=11)

            # Contrôle du nombre d'enfants sur la table PLAGE (0..13)
            enfants_brut = nettoyer_cellule(ligne.get('Enfts'))
            nb_enfants = None
            if enfants_brut and enfants_brut.lower() != 'nc':
                try:
                    valeur_enft = int(float(enfants_brut))
                    if enfant_min <= valeur_enft <= enfant_max:
                        nb_enfants = valeur_enft
                    else:
                        enregistrer_anomalie("Enfts", enfants_brut, f"Nombre d'enfants hors plage ({enfant_min}..{enfant_max})", "Stocké NULL")
                except ValueError:
                    enregistrer_anomalie("Enfts", enfants_brut, "Valeur non numérique pour le nombre d'enfants", "Stocké NULL")

            # Origine du contact
            origine_brute = nettoyer_cellule(ligne.get('Origine'))
            partenaire_depuis_origine = None
            code_origine = None
            if origine_brute:
                if 'AQTA' in origine_brute.upper():
                    partenaire_depuis_origine = 'PJ AQTA'
                elif 'QUEST' in origine_brute.upper():
                    partenaire_depuis_origine = 'PJ Questembert'
                origine_corrigee = corrections_strictes.get("origine", {}).get(origine_brute, origine_brute)
                if origine_corrigee != origine_brute:
                    log_normalisations.append({
                        "onglet": nom_onglet, "ligne": numero_ligne_excel,
                        "colonne": "Origine", "avant": origine_brute, "apres": origine_corrigee,
                    })
                if origine_corrigee in modalites.get(("ENTRETIEN", 13), set()):
                    code_origine = origine_corrigee
                else:
                    enregistrer_anomalie("Origine", origine_brute, "Code origine absent de MODALITE", "Stocké NULL — à valider avec le client")

            # Date de l'entretien et partenaire
            partenaire_brut = nettoyer_cellule(ligne.get('Partenaire'))
            nom_partenaire = partenaire_depuis_origine or 'Néant'
            date_entretien = f"{int(annee_cible)}-{numero_mois:02d}-01"

            if partenaire_brut:
                match_date = re.search(r'(\d{1,2})/(\d{1,2})', partenaire_brut)
                if match_date and 1 <= int(match_date.group(1)) <= 31 and 1 <= int(match_date.group(2)) <= 12:
                    date_entretien = f"{int(annee_cible)}-{int(match_date.group(2)):02d}-{int(match_date.group(1)):02d}"

                part_min = partenaire_brut.lower()
                if 'aqta' in part_min:
                    nom_partenaire = 'PJ AQTA'
                elif 'quest' in part_min:
                    nom_partenaire = 'PJ Questembert'
                elif 'avocat mineur' in part_min:
                    nom_partenaire = 'Avocat Mineur'
                elif 'avocat' in part_min:
                    nom_partenaire = 'Avocat'
                elif 'conciliateur' in part_min:
                    nom_partenaire = 'Conciliateur'
                elif 'notaire' in part_min:
                    nom_partenaire = 'Notaire'
                elif 'défenseur' in part_min or 'defenseur' in part_min:
                    nom_partenaire = 'Défenseur des Droit'
                elif 'néant' in part_min or 'neant' in part_min:
                    nom_partenaire = 'Néant'
                else:
                    enregistrer_anomalie("Partenaire", partenaire_brut, "Libellé partenaire absent de VALEURS_C", "Affecté à 'Néant'")

            nom_commune = resoudre_commune(nettoyer_cellule(ligne.get('Domicile')), nom_onglet, numero_ligne_excel, enregistrer_anomalie)

            lot_entretiens.append((
                date_entretien, code_mode, code_duree, code_sexe, code_age, code_vient_pour,
                code_sit_fam, nb_enfants, code_modele_fam, code_profession, code_ressource,
                code_origine, nom_commune, nom_partenaire,
            ))

            # Extraction des demandes (Dem.1 à Dem.3) puis des solutions (Sol.1 à Sol.3)
            demandes_ligne = extraire_codes_multiples(
                ligne, ('Dem.1', 'Dem.2', 'Dem.3'), corrections_strictes.get("demande", {}),
                modalites.get(("DEMANDE", 3), set()), "Code demande inconnu (absent de MODALITE)",
                nom_onglet, numero_ligne_excel, log_normalisations, enregistrer_anomalie,
            )
            solutions_ligne = extraire_codes_multiples(
                ligne, ('Sol.1', 'Sol.2', 'Sol.3'), corrections_strictes.get("reponse", {}),
                modalites.get(("SOLUTION", 3), set()), "Code solution inconnu (absent de MODALITE)",
                nom_onglet, numero_ligne_excel, log_normalisations, enregistrer_anomalie,
            )
            demandes_par_entretien.append(demandes_ligne)
            solutions_par_entretien.append(solutions_ligne)

    # Insertion par lots dans ENTRETIEN, DEMANDE, SOLUTION et ANOMALIE_IMPORT
    ids_inseres = db.bulk_insert(
        "entretien",
        ["date_ent", "mode", "duree", "sexe", "age", "vient_pr",
         "sit_fam", "enfant", "modele_fam", "profession", "ress",
         "origine", "commune", "partenaire"],
        lot_entretiens,
        returning="num",
        chunk_size=200,
    )

    lot_demandes = []
    lot_solutions = []
    for id_ent, demandes_ent, solutions_ent in zip(ids_inseres, demandes_par_entretien, solutions_par_entretien):
        num_ent = int(id_ent)
        for position, code_dem in demandes_ent:
            lot_demandes.append((num_ent, position, code_dem))
        for position, code_sol in solutions_ent:
            lot_solutions.append((num_ent, position, code_sol))

    db.bulk_insert("demande", ["num", "pos", "nature"], lot_demandes, chunk_size=500)
    db.bulk_insert("solution", ["num", "pos", "nature"], lot_solutions, chunk_size=500)
    db.bulk_insert(
        "anomalie_import",
        ["annee", "onglet", "ligne_excel", "cellule_excel", "num_fiche",
         "colonne", "valeur_brute", "commentaire", "type_anomalie", "action_prise", "statut"],
        anomalies_pour_bdd,
        chunk_size=200,
    )
    db.commit()
    db.close()

    # Export des fichiers de contrôle qualité
    df_anomalies_out = pd.DataFrame(anomalies_pour_csv)
    if export_csv_path:
        df_anomalies_out.to_csv(export_csv_path, sep=";", index=False, encoding="utf-8-sig")
    if export_audit_path:
        with pd.ExcelWriter(export_audit_path, engine="openpyxl") as writer:
            df_anomalies_out.to_excel(writer, sheet_name="Anomalies_Lignes_Bizarres", index=False)
            pd.DataFrame(log_normalisations).to_excel(writer, sheet_name="Normalisations_Appliquees", index=False)

    if db.is_neon_https:
        moteur = "Neon HTTPS SQL (Port 443 / MLD Définitif)"
    elif db.is_postgres:
        moteur = "PostgreSQL Direct (Neon / MLD Définitif)"
    else:
        moteur = "SQLite (Local / MLD Définitif)"

    return {
        "moteur_bdd": moteur,
        "onglets_lus": len(onglets_presents),
        "entretiens_importes": len(lot_entretiens),
        "demandes_inserees": len(lot_demandes),
        "reponses_inserees": len(lot_solutions),
        "normalisations_deterministes": len(log_normalisations),
        "anomalies_consignees_sans_invention": len(anomalies_pour_csv),
        "fichier_csv_anomalies": export_csv_path,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline ETL — Maison du Droit de Vannes")
    parser.add_argument("excel_file", nargs="?", default="24 12 Mais.Droit STATS 2024.xlsx", help="Chemin du classeur Excel")
    parser.add_argument("--db-url", default=None, help="URL PostgreSQL Neon ou SQLite")
    parser.add_argument("--annee", type=int, default=2024, help="Année cible (défaut : 2024)")
    parser.add_argument("--mode", choices=["replace_year", "append", "reset_all"], default="reset_all", help="Mode d'import")
    parser.add_argument("--csv-anomalies", default=None, help="Chemin du CSV d'anomalies")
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
    for cle, valeur in rapport.items():
        print(f"  - {cle}: {valeur}")
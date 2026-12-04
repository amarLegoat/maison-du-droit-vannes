import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import pandas as pd


def resolve_db_url(explicit_url=None):
    """Récupère l'URL de la base : argument > variable DATABASE_URL > SQLite local."""
    if explicit_url and str(explicit_url).strip():
        return str(explicit_url).strip()
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if env_url:
        return env_url
    return "sqlite:///maison_droit.db"


class NeonHttpsBackend:
    """Client SQL passant par l'API HTTPS de Neon (port 443) si le port 5432 est bloqué."""

    def __init__(self, db_url):
        self.db_url = db_url
        hote = urllib.parse.urlparse(db_url).hostname
        if not hote:
            raise ValueError("URL PostgreSQL Neon invalide.")
        self.endpoint = f"https://{hote}/sql"

    def _convertir_parametres(self, sql):
        """Convertit les marqueurs '?' ou '%s' en '$1, $2, ...' pour Neon HTTPS."""
        compteur = 0
        resultat = []
        i = 0
        while i < len(sql):
            if sql[i] == "?":
                compteur += 1
                resultat.append(f"${compteur}")
                i += 1
            elif sql[i:i + 2] == "%s":
                compteur += 1
                resultat.append(f"${compteur}")
                i += 2
            else:
                resultat.append(sql[i])
                i += 1
        return "".join(resultat)

    def query(self, sql, params=None):
        corps = {"query": self._convertir_parametres(sql)}
        if params is not None:
            corps["params"] = list(params)

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(corps, default=str).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Neon-Connection-String": self.db_url,
                "Neon-Array-Mode": "true",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Erreur Neon HTTPS ({e.code}) : {detail}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Erreur réseau Neon HTTPS : {e.reason}") from e

        colonnes = [f["name"] for f in data.get("fields", [])]
        lignes = [tuple(r) for r in data.get("rows", [])]
        return colonnes, lignes


class UniversalDB:
    """
    Adaptateur de connexion BDD à 3 niveaux :
    1) PostgreSQL direct (port 5432) -> Streamlit Cloud / réseau ouvert
    2) Repli automatique Neon HTTPS (port 443) -> réseau filtré (IUT)
    3) SQLite local -> mode hors-ligne
    """

    def __init__(self, db_url=None):
        self.db_url = resolve_db_url(db_url)
        if self.db_url.startswith("postgres://"):
            self.db_url = "postgresql://" + self.db_url[len("postgres://"):]

        self.is_postgres = self.db_url.startswith("postgresql://")
        self.is_neon_https = False
        self.neon_https = None
        self.conn = None

        if self.is_postgres:
            try:
                import psycopg2
                self.conn = psycopg2.connect(self.db_url, connect_timeout=4)
                self.conn.autocommit = False
            except Exception:
                # Si le port 5432 ne répond pas sur Neon, on bascule sur le port 443
                if "neon.tech" in self.db_url:
                    self.neon_https = NeonHttpsBackend(self.db_url)
                    self.is_neon_https = True
                else:
                    raise
        else:
            chemin = self.db_url.replace("sqlite:///", "")
            self.conn = sqlite3.connect(chemin, check_same_thread=False)
            self.conn.execute("PRAGMA foreign_keys = ON;")

    def _sql(self, requete):
        if self.is_postgres and not self.is_neon_https:
            return requete.replace("?", "%s")
        return requete

    def execute(self, sql, params=None):
        if self.is_neon_https:
            return self.neon_https.query(sql, params)
        cur = self.conn.cursor()
        if params is not None:
            cur.execute(self._sql(sql), params)
        else:
            cur.execute(self._sql(sql))
        return cur

    def executemany(self, sql, liste_params):
        if not liste_params:
            return
        if self.is_neon_https:
            for p in liste_params:
                self.neon_https.query(sql, p)
            return
        cur = self.conn.cursor()
        cur.executemany(self._sql(sql), liste_params)
        return cur

    def fetchone(self, sql, params=None):
        if self.is_neon_https:
            _, lignes = self.neon_https.query(sql, params)
            return lignes[0] if lignes else None
        return self.execute(sql, params).fetchone()

    def fetchall(self, sql, params=None):
        if self.is_neon_https:
            _, lignes = self.neon_https.query(sql, params)
            return lignes
        return self.execute(sql, params).fetchall()

    def insert_returning_id(self, sql_returning, params):
        ligne = self.fetchone(sql_returning, params)
        return ligne[0] if ligne else None

    def bulk_insert(self, table, cols, rows, returning=None, chunk_size=200):
        """Insère plusieurs lignes par paquets (compatible 5432, 443 et SQLite)."""
        if not rows:
            return []

        col_str = ", ".join(cols)
        ret_sql = f" RETURNING {returning}" if returning else ""
        ids_retournes = []

        if self.is_neon_https:
            nb_cols = len(cols)
            for i in range(0, len(rows), chunk_size):
                paquet = rows[i:i + chunk_size]
                groupes = []
                params_plats = []
                for idx_ligne, ligne in enumerate(paquet):
                    debut = idx_ligne * nb_cols
                    marqueurs = ", ".join(f"${debut + j + 1}" for j in range(nb_cols))
                    groupes.append(f"({marqueurs})")
                    params_plats.extend(ligne)

                sql = f"INSERT INTO {table} ({col_str}) VALUES {', '.join(groupes)}{ret_sql}"
                _, res = self.neon_https.query(sql, params_plats)
                if returning:
                    ids_retournes.extend(r[0] for r in res)
            return ids_retournes

        if self.is_postgres:
            from psycopg2.extras import execute_values
            cur = self.conn.cursor()
            for i in range(0, len(rows), chunk_size):
                paquet = rows[i:i + chunk_size]
                res = execute_values(
                    cur,
                    f"INSERT INTO {table} ({col_str}) VALUES %s{ret_sql}",
                    paquet,
                    fetch=bool(returning),
                )
                if returning:
                    ids_retournes.extend(r[0] for r in res)
            return ids_retournes

        # Cas SQLite
        marqueurs = ", ".join(["?"] * len(cols))
        sql = f"INSERT INTO {table} ({col_str}) VALUES ({marqueurs}){ret_sql}"
        if returning:
            for ligne in rows:
                ids_retournes.append(self.insert_returning_id(sql, ligne))
        else:
            self.executemany(sql, rows)
        return ids_retournes

    def read_df(self, sql, params=None):
        """Exécute une requête SELECT et retourne directement un DataFrame Pandas."""
        if self.is_neon_https:
            colonnes, lignes = self.neon_https.query(sql, params)
            return pd.DataFrame(lignes, columns=colonnes)
        if self.is_postgres:
            cur = self.conn.cursor()
            cur.execute(self._sql(sql), params or ())
            colonnes = [desc[0] for desc in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=colonnes)
        return pd.read_sql_query(sql, self.conn, params=params)

    def commit(self):
        if self.conn is not None:
            self.conn.commit()

    def close(self):
        if self.conn is not None:
            self.conn.close()
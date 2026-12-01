import json
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import pandas as pd


def resolve_db_url(explicit_url=None):
    """Résout la cible BDD : argument > variable d'env DATABASE_URL / SUPABASE_URL > SQLite local."""
    if explicit_url and str(explicit_url).strip():
        return str(explicit_url).strip()
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if env_url:
        return env_url
    supa_url = os.environ.get("SUPABASE_URL", "").strip()
    if supa_url:
        return supa_url
    return "sqlite:///maison_droit.db"


def resolve_supabase_key(explicit_key=None):
    if explicit_key and str(explicit_key).strip():
        return str(explicit_key).strip()
    for var_name in ("SUPABASE_KEY", "SUPABASE_ANON_KEY", "SUPABASE_PUBLISHABLE_KEY"):
        val = os.environ.get(var_name, "").strip()
        if val:
            return val
    return ""


class NeonHttpsBackend:
    """
    Client SQL léger passant par l'API HTTPS native de Neon (port 443) :
    contourne le blocage du port PostgreSQL 5432 sur le réseau de l'IUT.
    """

    def __init__(self, db_url: str):
        self.db_url = db_url
        parsed = urllib.parse.urlparse(db_url)
        if not parsed.hostname:
            raise ValueError("URL PostgreSQL Neon invalide (hôte manquant).")
        self.endpoint = f"https://{parsed.hostname}/sql"

    @staticmethod
    def _to_dollar_params(sql: str) -> str:
        idx = 0
        def _repl(_):
            nonlocal idx
            idx += 1
            return f"${idx}"
        return re.sub(r"\?|%s", _repl, sql)

    def query(self, sql: str, params=None):
        q = self._to_dollar_params(sql)
        payload = {"query": q}
        if params is not None:
            payload["params"] = [None if p is None else p for p in params]
        data = json.dumps(payload, default=str).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Neon-Connection-String": self.db_url,
                "Neon-Array-Mode": "true",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Erreur Neon HTTPS ({exc.code}) : {err_body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Erreur réseau Neon HTTPS : {exc.reason}") from exc

        fields = [f["name"] for f in res.get("fields", [])]
        rows = [tuple(r) for r in res.get("rows", [])]
        return fields, rows


class UniversalDB:
    """
    Adaptateur universel :
    1) PostgreSQL direct (postgresql://...) -> port 5432 (Streamlit Cloud / réseau ouvert)
    2) Repli automatique Neon HTTPS SQL (port 443) si le port 5432 est bloqué (réseau IUT)
    3) SQLite local (sqlite:///maison_droit.db) -> hors-ligne
    """

    def __init__(self, db_url=None, supabase_key=None):
        self.db_url = resolve_db_url(db_url)
        if self.db_url.startswith("postgres://"):
            self.db_url = "postgresql://" + self.db_url[len("postgres://"):]

        self.is_https_supabase = self.db_url.startswith("https://")
        self.is_postgres = self.db_url.startswith("postgresql://")
        self.is_neon_https = False
        self.neon_https = None
        self.https = None
        self.conn = None

        if self.is_https_supabase:
            raise RuntimeError("Le mode Supabase HTTPS n'est plus utilisé. Renseignez DATABASE_URL (Neon).")
        elif self.is_postgres:
            try:
                import psycopg2
                self.conn = psycopg2.connect(self.db_url, connect_timeout=4)
                self.conn.autocommit = False
            except Exception:
                if "neon.tech" in self.db_url:
                    self.neon_https = NeonHttpsBackend(self.db_url)
                    self.is_neon_https = True
                else:
                    raise
        else:
            path = self.db_url.replace("sqlite:///", "") if self.db_url.startswith("sqlite:///") else self.db_url
            self.sqlite_path = path
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.execute("PRAGMA foreign_keys = ON;")

    def _adapt_sql(self, sql):
        if self.is_postgres and not self.is_neon_https:
            return sql.replace("?", "%s")
        return sql

    def execute(self, sql, params=None):
        if self.is_neon_https:
            return self.neon_https.query(sql, params)
        cur = self.conn.cursor()
        q = self._adapt_sql(sql)
        cur.execute(q, params) if params is not None else cur.execute(q)
        return cur

    def executemany(self, sql, seq_params):
        if not seq_params:
            return
        if self.is_neon_https:
            for p in seq_params:
                self.neon_https.query(sql, p)
            return
        cur = self.conn.cursor()
        cur.executemany(self._adapt_sql(sql), seq_params)
        return cur

    def fetchone(self, sql, params=None):
        if self.is_neon_https:
            _, rows = self.neon_https.query(sql, params)
            return rows[0] if rows else None
        cur = self.execute(sql, params)
        return cur.fetchone()

    def fetchall(self, sql, params=None):
        if self.is_neon_https:
            _, rows = self.neon_https.query(sql, params)
            return rows
        cur = self.execute(sql, params)
        return cur.fetchall()

    def insert_returning_id(self, sql_with_returning, params):
        row = self.fetchone(sql_with_returning, params)
        return row[0] if row else None

    def bulk_insert(self, table: str, cols: list, rows: list, returning: str = None, chunk_size: int = 200):
        """Insertion rapide par lots compatible PostgreSQL direct, Neon HTTPS (443) et SQLite."""
        if not rows:
            return []
        col_str = ", ".join(cols)
        ret_clause = f" RETURNING {returning}" if returning else ""
        results = []

        if self.is_neon_https:
            ncols = len(cols)
            for i in range(0, len(rows), chunk_size):
                chunk = rows[i:i + chunk_size]
                placeholders = []
                flat_params = []
                for r_idx, row in enumerate(chunk):
                    base = r_idx * ncols
                    ph = ", ".join(f"${base + c_idx + 1}" for c_idx in range(ncols))
                    placeholders.append(f"({ph})")
                    flat_params.extend(row)
                sql = f"INSERT INTO {table} ({col_str}) VALUES {', '.join(placeholders)}{ret_clause}"
                _, res_rows = self.neon_https.query(sql, flat_params)
                if returning:
                    results.extend([r[0] for r in res_rows])
            return results

        if self.is_postgres:
            from psycopg2.extras import execute_values
            cur = self.conn.cursor()
            for i in range(0, len(rows), chunk_size):
                chunk = rows[i:i + chunk_size]
                res = execute_values(
                    cur,
                    f"INSERT INTO {table} ({col_str}) VALUES %s{ret_clause}",
                    chunk,
                    fetch=bool(returning),
                )
                if returning:
                    results.extend([r[0] for r in res])
            return results

        # SQLite
        ph = ", ".join(["?"] * len(cols))
        sql = f"INSERT INTO {table} ({col_str}) VALUES ({ph}){ret_clause}"
        if returning:
            for row in rows:
                results.append(self.insert_returning_id(sql, row))
        else:
            self.executemany(sql, rows)
        return results

    def read_df(self, sql, params=None):
        if self.is_neon_https:
            fields, rows = self.neon_https.query(sql, params)
            return pd.DataFrame(rows, columns=fields)
        q = self._adapt_sql(sql)
        if self.is_postgres:
            cur = self.conn.cursor()
            cur.execute(q, params or ())
            cols = [desc[0] for desc in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)
        return pd.read_sql_query(q, self.conn, params=params)

    def commit(self):
        if self.conn is not None:
            self.conn.commit()

    def close(self):
        if self.conn is not None:
            self.conn.close()
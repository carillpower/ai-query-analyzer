# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.db import Database

log = logging.getLogger(__name__)

_NOTES_PATH = Path(__file__).with_name("schema_notes.yaml")




_CORE_TABLES = ("film", "rental", "payment", "customer", "inventory", "store", "staff")


@dataclass(frozen=True)
class TableInfo:







    name: str
    row_estimate: int
    columns: list[tuple[str, str, bool]]
    primary_key: list[str]
    foreign_keys: list[tuple[str, str, str]]

    def column_names(self) -> set[str]:

        return {c[0] for c in self.columns}


class SchemaDigest:







    def __init__(self, db: Database, schema_version: str) -> None:

        self._db = db
        self._version = schema_version
        self._tables: dict[str, TableInfo] = {}
        self._text: str = ""
        self._notes: dict[str, Any] = {}


    async def refresh(self) -> None:





        tables = await self._load_tables()
        columns = await self._load_columns()
        pks = await self._load_primary_keys()
        fks = await self._load_foreign_keys()
        self._notes = _load_notes()

        built: dict[str, TableInfo] = {}
        for name, rows in tables.items():
            if name.startswith("pg_") or name.startswith("sql_"):
                continue
            built[name] = TableInfo(
                name=name,
                row_estimate=rows,
                columns=columns.get(name, []),
                primary_key=pks.get(name, []),
                foreign_keys=fks.get(name, []),
            )
        self._tables = built
        self._text = self._render()
        log.info(
            "schema digest built",
            extra={"fields": {"tables": len(built), "chars": len(self._text)}},
        )


    @property
    def text(self) -> str:

        return self._text

    @property
    def table_names(self) -> set[str]:

        return set(self._tables)

    def has_column(self, table: str, column: str) -> bool:





        info = self._tables.get(table)
        return bool(info and column in info.column_names())

    def column_names(self, table: str) -> set[str]:




        info = self._tables.get(table)
        return info.column_names() if info else set()

    def search(self, query: str, limit: int = 12) -> str:




        terms = [t for t in query.lower().replace(",", " ").split() if len(t) > 2]
        if not terms:
            return self._text

        scored: list[tuple[int, str]] = []
        for name, info in self._tables.items():
            haystack = " ".join([name, *info.column_names()]).lower()
            score = sum(3 if term in name else haystack.count(term) for term in terms)
            if score:
                scored.append((score, name))

        scored.sort(reverse=True)
        selected = [name for _, name in scored[:limit]]
        if not selected:
            return self._text


        expanded: list[str] = list(selected)
        for name in selected:
            for _, ref_table, _ in self._tables[name].foreign_keys:
                if ref_table in self._tables and ref_table not in expanded:
                    expanded.append(ref_table)

        return self._render(include=expanded)


    async def _load_tables(self) -> dict[str, int]:






        sql = """
            SELECT c.relname AS table_name,
                   GREATEST(c.reltuples::bigint, 0) AS row_estimate
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relkind IN ('r', 'p')
            ORDER BY c.relname
        """
        result = await self._db.fetch(sql, max_rows=500)
        rows = getattr(result, "rows", [])
        return {r["table_name"]: int(r["row_estimate"]) for r in rows}

    async def _load_columns(self) -> dict[str, list[tuple[str, str, bool]]]:







        sql = """
            SELECT table_name, column_name,
                   CASE
                     WHEN data_type = 'character varying' AND character_maximum_length IS NOT NULL
                       THEN 'varchar(' || character_maximum_length || ')'
                     WHEN data_type = 'numeric' AND numeric_precision IS NOT NULL
                       THEN 'numeric(' || numeric_precision || ',' || coalesce(numeric_scale,0) || ')'
                     WHEN data_type = 'timestamp with time zone' THEN 'timestamptz'
                     WHEN data_type = 'timestamp without time zone' THEN 'timestamp'
                     WHEN data_type = 'double precision' THEN 'float8'
                     ELSE data_type
                   END AS data_type,
                   is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position
        """
        result = await self._db.fetch(sql, max_rows=5000)
        out: dict[str, list[tuple[str, str, bool]]] = {}
        for row in getattr(result, "rows", []):
            out.setdefault(row["table_name"], []).append(
                (row["column_name"], row["data_type"], row["is_nullable"] == "YES")
            )
        return out

    async def _load_primary_keys(self) -> dict[str, list[str]]:





        sql = """
            SELECT tc.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name
             AND kcu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema = 'public'
            ORDER BY tc.table_name, kcu.ordinal_position
        """
        result = await self._db.fetch(sql, max_rows=2000)
        out: dict[str, list[str]] = {}
        for row in getattr(result, "rows", []):
            out.setdefault(row["table_name"], []).append(row["column_name"])
        return out

    async def _load_foreign_keys(self) -> dict[str, list[tuple[str, str, str]]]:







        sql = """
            SELECT con.conrelid::regclass::text AS table_name,
                   att.attname                  AS column_name,
                   con.confrelid::regclass::text AS ref_table,
                   fatt.attname                 AS ref_column
            FROM pg_constraint con
            JOIN pg_class     rel  ON rel.oid = con.conrelid
            JOIN pg_namespace nsp  ON nsp.oid = rel.relnamespace
            JOIN pg_attribute att  ON att.attrelid = con.conrelid
                                  AND att.attnum = ANY (con.conkey)
            JOIN pg_attribute fatt ON fatt.attrelid = con.confrelid
                                  AND fatt.attnum = ANY (con.confkey)
            WHERE con.contype = 'f'
              AND nsp.nspname = 'public'
            ORDER BY 1, 2
        """
        result = await self._db.fetch(sql, max_rows=2000)
        out: dict[str, list[tuple[str, str, str]]] = {}
        for row in getattr(result, "rows", []):
            out.setdefault(row["table_name"], []).append(
                (row["column_name"], row["ref_table"], row["ref_column"])
            )
        return out


    def _render(self, include: list[str] | None = None) -> str:






        notes_tables: dict[str, Any] = (self._notes or {}).get("tables", {}) or {}
        names = include if include is not None else list(self._tables)

        ordered = [n for n in _CORE_TABLES if n in names]
        ordered += [n for n in names if n not in ordered]

        lines: list[str] = [
            f"-- Pagila schema (version {self._version}). "
            f"Read-only. {len(self._tables)} tables in schema public.",
            "",
        ]

        for name in ordered:
            info = self._tables.get(name)
            if info is None:
                continue

            note = notes_tables.get(name) or {}
            purpose = note.get("purpose")
            lines.append(f"TABLE {name} (~{info.row_estimate} rows)")
            if purpose:
                lines.append(f"  purpose: {purpose}")

            for col, ctype, nullable in info.columns:
                flags = []
                if col in info.primary_key:
                    flags.append("PK")
                for fk_col, ref_table, ref_col in info.foreign_keys:
                    if fk_col == col:
                        flags.append(f"FK->{ref_table}.{ref_col}")
                suffix = f"  [{', '.join(flags)}]" if flags else ""
                null_note = "" if nullable else " NOT NULL"
                lines.append(f"  {col} {ctype}{null_note}{suffix}")

            for key, values in (note.get("values") or {}).items():
                lines.append(f"  values[{key}]: {', '.join(map(str, values))}")
            for gotcha in note.get("gotchas") or []:
                lines.append(f"  note: {gotcha}")
            lines.append("")

        glossary = (self._notes or {}).get("glossary") or {}
        if glossary and include is None:
            lines.append("DEFINITIONS")
            for term, definition in glossary.items():
                lines.append(f"  {term}: {definition}")

        return "\n".join(lines).rstrip() + "\n"


def _load_notes() -> dict[str, Any]:






    if not _NOTES_PATH.exists():
        return {}
    try:
        with _NOTES_PATH.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if not isinstance(data, dict):
            log.warning("schema_notes.yaml is not a mapping; ignoring")
            return {}
        return data
    except Exception as exc:

        log.warning("could not load schema_notes.yaml", extra={"fields": {"error": str(exc)}})
        return {}

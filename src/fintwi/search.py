"""Build one private SQLite projection per authorized set of documents and pages."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .registry import locked_directory
from .source import read_stable

DDL = """
CREATE TABLE pages(doc TEXT, rev TEXT, n INTEGER, title TEXT, institution TEXT,
 published TEXT, status TEXT, body TEXT, folded TEXT, figures TEXT, metrics TEXT,
 UNIQUE(doc,n));
CREATE VIRTUAL TABLE words USING fts5(folded,tokenize='trigram');
"""


def checked_id(value):
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid_id")
    return value


def records(root, scope):
    for doc, allowed in sorted(scope.items()):
        if not isinstance(allowed, list) or any(
            type(n) != int or n < 1 for n in allowed
        ):
            raise TypeError("invalid_scope")
        if not allowed:
            continue
        parent = root / "documents" / checked_id(doc)
        revision = checked_id(read_stable(root, parent / "current").decode())
        folder = parent / revision
        report = json.loads(read_stable(root, folder / "report.json"))
        pages = report["pages"]
        if (
            report["document"] != doc
            or max(allowed) > len(pages)
            or [p["number"] for p in pages] != list(range(1, len(pages) + 1))
        ):
            raise ValueError("mismatched_report")
        meta = [
            report[k] if 1 in allowed else None
            for k in ("label", "institution", "published")
        ]
        partial = len(set(allowed)) != len(pages)
        for n in sorted(set(allowed)):
            p = pages[n - 1]
            if partial and p["status"] == "review":
                continue
            figures = []
            for item in report["figures"]:
                if item["page"] != n:
                    continue
                sha = checked_id(item["sha256"])
                name = "images/" + sha + ".png"
                if (
                    item["path"] != name
                    or hashlib.sha256(read_stable(root, folder / name)).hexdigest()
                    != sha
                ):
                    raise ValueError("bad_image")
                figures.append(name)
            metrics = []
            for m in report["metrics"]:
                if m["page"] != n or p["status"] == "review" or 1 not in allowed:
                    continue
                if (
                    all(
                        m.get(k)
                        for k in (
                            "subject",
                            "area",
                            "period",
                            "metric",
                            "unit",
                            "basis",
                            "evidence",
                        )
                    )
                    and m["evidence"] in p["text"]
                    and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", m["value"])
                    and m["value"] in m["evidence"].replace(",", "")
                ):
                    metrics.append(m)
            yield (
                doc,
                revision,
                n,
                *meta,
                p["status"],
                p["text"],
                p["text"].casefold(),
                json.dumps(figures),
                json.dumps(metrics, ensure_ascii=False),
            )


def rebuild(root, index, scope):
    if not isinstance(scope, dict):
        raise TypeError("invalid_scope")
    if index.resolve() != index.absolute() or index.resolve().is_relative_to(
        (root / "documents").resolve()
    ):
        raise ValueError("unsafe_index")
    with locked_directory(index), tempfile.TemporaryDirectory(dir=index) as td:
        tmp = Path(td) / "next.db"
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript(DDL)
            db.executemany(
                "INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?)", records(root, scope)
            )
            db.execute("INSERT INTO words(rowid,folded) SELECT rowid,folded FROM pages")
            db.execute("INSERT INTO words(words) VALUES('integrity-check')")
            db.commit()
            size = db.execute("SELECT count(*) FROM pages").fetchone()[0]
            if (
                db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("SELECT count(*) FROM words").fetchone()[0] != size
            ):
                raise ValueError("invalid_index")
        tmp.chmod(0o600)
        os.replace(tmp, index / "search.db")
    return size


def search(
    index,
    query,
    *,
    aliases=None,
    since=None,
    until=None,
    institution=None,
    metric=None,
    limit=20,
    doc=None,
    page=None,
):
    groups = (aliases or {}).get(query, [[query]])
    if not groups or not isinstance(groups, list) or limit < 1:
        raise ValueError("invalid_query")
    where = []
    args = []
    for field, value in [
        ("published>=", since),
        ("published<=", until),
        ("institution=", institution),
        ("doc=", doc),
        ("n=", page),
    ]:
        if value is not None:
            where.append(field + "?")
            args.append(value)
    terms = []
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError("invalid_group")
        alternatives = []
        for term in group:
            if not isinstance(term, str) or not term.strip() or "\x00" in term:
                raise ValueError("empty_term")
            term = term.casefold()
            terms.append(term)
            if len(term) < 3:
                alternatives.append("instr(folded,?)>0")
                args.append(term)
            else:
                alternatives.append(
                    "rowid IN (SELECT rowid FROM words WHERE words MATCH ?) AND instr(folded,?)>0"
                )
                args.extend(['"' + term.replace('"', '""') + '"', term])
        where.append("(" + " OR ".join(alternatives) + ")")
    sql = (
        "SELECT * FROM pages WHERE "
        + " AND ".join(where)
        + " ORDER BY published DESC,doc,n"
    )
    hits = []
    uri = (index / "search.db").absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute(sql, args):
            numbers = [
                m
                for m in json.loads(row["metrics"])
                if metric is None or m["metric"] == metric
            ]
            if metric and not numbers:
                continue
            positions = [row["folded"].find(t) for t in terms]
            pos = min(i for i in positions if i >= 0)
            hits.append(
                {
                    "document": row["doc"],
                    "version": row["rev"],
                    "page": row["n"],
                    "title": row["title"],
                    "institution": row["institution"],
                    "published": row["published"],
                    "status": row["status"],
                    "snippet": row["body"][max(0, pos - 85) : pos + 175],
                    "figures": json.loads(row["figures"]),
                    "metrics": numbers,
                }
            )
            if len(hits) >= limit:
                break
    return hits


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="command", required=True)
    build = subs.add_parser("rebuild")
    build.add_argument("--archive", type=Path, required=True)
    build.add_argument("--scope", type=Path, required=True)
    query = subs.add_parser("search")
    for p in (query, build):
        p.add_argument("--index", required=True, type=Path)
    query.add_argument("query")
    query.add_argument("--aliases", type=Path)
    for key in ("since", "until", "institution", "metric", "doc"):
        query.add_argument("--" + key)
    query.add_argument("--limit", type=int, default=20)
    query.add_argument("--page", type=int)
    args = vars(parser.parse_args())
    if args.pop("command") == "rebuild":
        result = rebuild(
            args["archive"], args["index"], json.loads(args["scope"].read_bytes())
        )
    else:
        if args["aliases"]:
            args["aliases"] = json.loads(args["aliases"].read_bytes())
        result = search(**args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

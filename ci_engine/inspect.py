"""Look inside a folder of exports and draft the mapping that connects it to the engine.

  python3 -m ci_engine.inspect <folder> [--name <source name>]

For every data file in the folder, and inside any zip in it, it prints the file's name, how
many rows it has, and each column's name with what kind of values it holds (date and its
format, email, link, number, yes/no, short label, text). It never prints the values
themselves, so the report is safe to share.

Then it writes <folder>/mapping.draft.json: a first guess at which file is a list of people,
which holds the business's own posts or actions, and which holds events, and which column
means what. It is a draft: read it, correct it, and save it as the source's mapping.
"""
import argparse
import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path

from .normalise import DATE_FORMATS, _rows_from_text

DATA_EXT = (".csv", ".json", ".jsonl", ".tsv")


def files_in(folder):
    folder = Path(folder)
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.suffix.lower() in DATA_EXT and not p.name.endswith(".draft.json"):
            yield str(p.relative_to(folder)), p.read_text(encoding="utf-8-sig", errors="replace")
        elif p.is_file() and p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p) as z:
                for n in sorted(z.namelist()):
                    if n.lower().endswith(DATA_EXT):
                        yield f"{p.relative_to(folder)}:{n}", z.read(n).decode("utf-8-sig", errors="replace")


def _header_columns(text, delimiter):
    for line in text.splitlines()[:30]:
        cells = [c.strip() for c in next(csv.reader([line], delimiter=delimiter), [])]
        if len([c for c in cells if c]) >= 2 and not any(re.fullmatch(r"[\d\s:/.+-]+", c) for c in cells if c):
            return cells
    return []


def kind_of(values):
    vals = [str(v).strip() for v in values if v is not None and str(v).strip()][:200]
    if not vals:
        return "empty"

    def share(test):
        return sum(1 for v in vals if test(v)) / len(vals)

    if share(lambda v: "@" in v and "." in v.split("@")[-1] and " " not in v) > 0.8:
        return "email"
    if share(lambda v: v.lower().startswith(("http://", "https://", "www."))) > 0.8:
        return "link"
    if share(lambda v: re.fullmatch(r"\d{10}(\d{3})?", v) is not None) > 0.8:
        return "date (seconds since 1970)"
    for f in ["iso"] + DATE_FORMATS:
        def ok(v, f=f):
            from datetime import datetime
            try:
                if f == "iso":
                    datetime.fromisoformat(v.replace("Z", "+00:00"))
                else:
                    datetime.strptime(v, f)
                return True
            except ValueError:
                return False
        if share(ok) > 0.8:
            return "date (ISO)" if f == "iso" else f"date ({f})"
    if share(lambda v: v.lower() in ("true", "false", "yes", "no", "0", "1")) > 0.9:
        return "yes/no"
    if share(lambda v: re.fullmatch(r"[£$€]?-?[\d,]+(\.\d+)?p?", v) is not None) > 0.8:
        return "number"
    if len(set(vals)) <= max(8, len(vals) // 20) and max(len(v) for v in vals) <= 30:
        return f"label ({len(set(vals))} different values)"
    return "text"


NAME_HINTS = {
    "email": ["email", "e-mail"],
    "handle": ["url", "profile", "handle", "username", "link"],
    "company_name": ["company", "organization", "organisation", "employer"],
    "amount": ["amount", "price", "revenue", "total", "paid"],
    "text": ["text", "body", "message", "comment", "content", "title", "subject", "commentary"],
}
OWN_POST_FILES = ["post", "share", "issue", "article", "video", "newsletter"]
OWN_ACTION_FILES = {"comment": "comment", "reaction": "like", "like": "like", "repost": "share", "vote": "like"}


EVENT_FILES = ["open", "click", "event", "activity", "payment", "order", "visit", "view", "invoice", "transaction",
               "deliver", "sent", "send", "read"]


def draft_spec(name, columns, kinds, rows=()):
    low = {c: c.lower() for c in columns}

    def find(words, kind_prefix=None):
        for c in columns:
            if any(w in low[c] for w in words) and (kind_prefix is None or kinds[c].startswith(kind_prefix)):
                return c
        return None

    dates = [c for c in columns if kinds[c].startswith("date")]
    date_fmt = next((re.search(r"\((%[^)]*)\)", kinds[c]).group(1) for c in dates
                     if re.search(r"\((%[^)]*)\)", kinds[c])), None)
    email = next((c for c in columns if kinds[c] == "email"), None)
    first, last = find(["first name", "firstname"]), find(["last name", "lastname", "surname"])
    name_col = [first, last] if first and last else find(["full name", "name"])
    spec = {"file": name, "columns": {}}
    if date_fmt:
        spec["date_format"] = date_fmt
    base = name.split(":")[-1].split("/")[-1].lower()
    ids = [str(r.get(email, "")).strip().lower() for r in rows if email and r.get(email)]
    repeats = ids and len(set(ids)) < 0.8 * len(ids)   # the same person on many rows: things they did
    named = (first and last) or next((c for c in columns if low[c] in ("name", "full name", "fullname")), None)
    if (email or named) and not repeats and not any(w in base for w in EVENT_FILES) \
            and not (any(w in base for w in OWN_POST_FILES) and not email):
        section = "accounts"
        cols = {"id": email, "email": email, "name": name_col, "handle": find(NAME_HINTS["handle"], "link"),
                "company_name": find(NAME_HINTS["company_name"]),
                "first_seen": next((c for c in dates if any(w in low[c] for w in
                                    ("created", "subscri", "join", "connected", "signed", "start"))), dates[0] if dates else None)}
        spec["fixed"] = {"type": "person"}
        status = find(["plan", "status", "tier", "type", "active"], "label") or find(["active", "paid"], "yes/no")
        if status:
            spec["_check"] = (f"'{status}' looks like a plan or status: if it shows who pays, add an 'events' rule "
                              "that turns paying rows into monthly payments (see ci_engine/normalise.py)")
    elif any(w in base for w in OWN_POST_FILES) and not email:
        section = "own_posts"
        cols = {"time": dates[0] if dates else None, "text": find(NAME_HINTS["text"]),
                "id": find(["url", "link", "id"]), "about": find(["subject", "topic"])}
    elif any(w in base for w in OWN_ACTION_FILES) and not email:
        section = "own_activity"
        cols = {"time": dates[0] if dates else None, "text": find(NAME_HINTS["text"])}
        spec["fixed"] = {"kind": next(v for k, v in OWN_ACTION_FILES.items() if k in base)}
    else:
        section = "events"
        cols = {"account_id": email or find(["user", "member", "customer"]), "time": dates[0] if dates else None,
                "type": find(["event", "action"], "label"), "amount": find(NAME_HINTS["amount"], "number"),
                "ref": find(["post_id", "post", "item", "product"]), "text": find(NAME_HINTS["text"])}
        spec["_check"] = "check which column says what happened, and add 'types' for the engine's kinds"
    spec["columns"] = {k: v for k, v in cols.items() if v}
    return section, spec


def main():
    ap = argparse.ArgumentParser(description="Look inside a folder of exports and draft its mapping")
    ap.add_argument("folder")
    ap.add_argument("--name", default=None, help="the source's name, e.g. substack")
    a = ap.parse_args()
    folder = Path(a.folder)
    if not folder.is_dir():
        sys.exit(f"No folder at {folder}")
    draft = {"_about": f"Draft mapping for {a.name or folder.name}. Check every line before using it."}
    found = 0
    for name, text in files_in(folder):
        found += 1
        fmt = "json" if name.endswith(".json") else "jsonl" if name.endswith(".jsonl") else "csv"
        delimiter = "\t" if name.endswith(".tsv") else max([",", ";", "\t"], key=lambda d: text[:2000].count(d))
        spec = {"file": name, "format": fmt, "delimiter": delimiter, "columns": {}}
        if fmt == "csv":
            cols = _header_columns(text, delimiter)
            spec["columns"] = {c: c for c in cols if c}
        elif fmt == "json":
            try:
                obj = json.loads(text)
            except ValueError:
                obj = None
            if isinstance(obj, dict):   # the list of records sits under a key, e.g. {"data": [...]}
                key = next((k for k, v in obj.items() if isinstance(v, list) and v and isinstance(v[0], dict)), None)
                if key:
                    spec["records"] = key
        try:
            rows = _rows_from_text(text, spec)
        except (ValueError, KeyError) as err:
            print(f"\n{name}: couldn't read ({type(err).__name__})")
            continue
        columns = list(dict.fromkeys(k for r in rows[:500] for k in r))
        kinds = {c: kind_of([r.get(c) for r in rows[:500]]) for c in columns}
        print(f"\n{name}  ({len(rows)} rows)")
        for c in columns:
            print(f"  {c}: {kinds[c]}")
        section, s = draft_spec(name, columns, kinds, rows)
        if spec.get("records"):
            s["records"] = spec["records"]
        if fmt != "csv":
            s["format"] = fmt
        if delimiter != ",":
            s["delimiter"] = delimiter
        draft.setdefault(section, []).append(s)
        print(f"  -> looks like: {section}")
    if not found:
        sys.exit(f"No data files (csv, json, jsonl, tsv, or zips of them) in {folder}")
    out = folder / "mapping.draft.json"
    out.write_text(json.dumps(draft, indent=1))
    print(f"\nDraft mapping written to {out}. It holds column names only, no values.")


if __name__ == "__main__":
    main()

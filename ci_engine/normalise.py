"""Data in: read any sources through their mappings and turn them into one standard shape.

The engine never reads a platform's columns directly. A mapping file says which column means
what. This module does the cleaning every source needs (amounts in mixed formats, missing or
late times, unknown event types, out-of-order rows, the same person appearing twice) and
combines several sources into one.

ONE SOURCE
  load(data_dir, mapping_path)       a folder and the mapping that describes its files

MANY SOURCES
  load(base_dir, sources_path)       a sources file listing each source's folder and mapping:
    {"sources": [{"name": "linkedin", "data": "linkedin/", "mapping": "mappings/linkedin.json"},
                 {"name": "substack", "data": "substack/", "mapping": "mappings/substack.json"}],
     "target": "target.json"}
  Each source is read on its own, then they are combined. Ids are prefixed with the source's
  name so they can't collide, the business's own account is one account across all of them,
  and the same person in two sources is matched (see MATCHING).

WHAT A MAPPING CAN SAY (every option works for any section, any platform)
  A section (accounts, events, record, relationships, own_posts, own_activity, audience_posts)
  is one file spec, or a list of them. A file spec:
    "file"       a path inside the folder; a pattern ("posts/*.csv"); or a file inside a zip
                 ("export.zip:Shares.csv"). Missing files are skipped and reported.
    "format"     csv (default), json (a list of objects, or "records" names the key holding it)
                 or jsonl. CSV options: "delimiter"; the header row is found even when the file
                 starts with notes above it.
    "columns"    standard field -> the file's column name, or a list of columns to join
                 ("name": ["First Name", "Last Name"]), or a column read through a pattern
                 ("id": {"column": "post_id", "pattern": "^(\\d+)"} keeps the leading number)
    "fixed"      standard field -> a value for every row ("kind": "comment")
    "where"      column -> value or list of values: only rows that match are read
    "date_format" for dates the readers below can't work out on their own (a strptime pattern)
    "events"     (accounts files only) turn a snapshot row into events, e.g. a subscriber list:
                 [{"type": "subscribe", "time": "created_at"},
                  {"type": "payment", "time": "paid_since", "when": {"plan": ["paid"]},
                   "repeat": "monthly", "until": "cancelled_at", "fixed_amount": 8}]
                 "repeat": "monthly" makes one event a month from that date until the "until"
                 column's date (or today, while the plan is still running).
    "company_name" (accounts files) a company named on a person's row becomes its own account,
                 and the person is linked to it.
  Event types are translated to the engine's kinds by "types" in the events section, or at the
  top of the mapping for types shared by every section.

MATCHING (the same person in different sources)
  Merged:  the same email; the same profile link or handle; within one source, the same name and
           the same email before the @ (one person signing up twice).
  Flagged, not merged: the same full name only. It is reported as "possible same person".
"""
import csv
import fnmatch
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class Account:
    id: str
    type: str
    name: str = ""
    email: str = ""
    handle: str = ""
    company_id: str = ""
    industry: str = ""
    size: str = ""
    funding: str = ""
    hiring: str = ""
    crm_stage: str = ""
    first_seen: str = ""
    added_via: str = ""
    merged_ids: list = field(default_factory=list)


ACCOUNT_FIELDS = ["id", "type", "name", "email", "handle", "company_id", "industry", "size",
                  "funding", "hiring", "crm_stage", "first_seen", "added_via"]


@dataclass
class Event:
    id: str
    account_id: str
    time: datetime
    source: str
    kind: str          # standard kind: payment, cancel, attention, engage, conversation, research, other
    raw_type: str
    ref: str = ""
    amount: float = None
    text: str = ""
    reply_hours: float = None
    time_estimated: bool = False


@dataclass
class Data:
    accounts: dict
    events: list
    record: list
    relationships: list
    target: dict
    issues: dict      # what the cleaning found and fixed, so it can be reported
    feeds: dict = field(default_factory=dict)   # own posts, own activity, audience posts (see FEEDS)


# Optional files about what the business itself does and what its audience posts. Each row
# keeps the mapped columns; "time" becomes a datetime and "account_id" the merged account.
FEEDS = ("own_posts", "own_activity", "audience_posts")


# ---------------------------------------------------------------- values

def parse_amount(value):
    """'£8.00', '8', '8.00', '1,500', '800p' -> pounds as float. Blank -> None."""
    if value is None:
        return None
    s = str(value).strip().lower().replace(",", "").replace("£", "").replace("gbp", "").strip()
    if not s:
        return None
    pence = s.endswith("p")
    s = s.rstrip("p").strip()
    try:
        n = float(s)
    except ValueError:
        return None
    return n / 100 if pence else n


# Date shapes seen in exports. Day before month, as in the UK; a mapping can set "date_format".
DATE_FORMATS = ["%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S",
                "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y",
                "%d %B %Y", "%a, %d %b %Y %H:%M:%S %Z", "%a %b %d %Y %H:%M:%S GMT%z"]


def parse_time(value, fmt=None):
    if value is None or str(value).strip() == "":
        return None
    s = str(value).strip()
    if fmt:
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=None)
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None) \
            if ("+" in s[10:] or s.endswith("Z")) else datetime.fromisoformat(s)
    except ValueError:
        pass
    if re.fullmatch(r"\d{10}(\d{3})?", s):   # seconds or milliseconds since 1970
        n = int(s)
        return datetime.fromtimestamp(n / 1000 if len(s) == 13 else n, tz=timezone.utc).replace(tzinfo=None)
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).replace(tzinfo=None)
        except ValueError:
            continue
    s2 = re.sub(r"\s*(UTC|GMT)$", "", s)
    if s2 != s:
        return parse_time(s2)
    return None


def _norm_email(e):
    return (e or "").strip().lower()


def _norm_handle(h):
    h = (h or "").strip().lower()
    h = re.sub(r"^https?://(www\.)?", "", h).rstrip("/")
    return h.lstrip("@")


def _norm_id(i):
    """Ids are compared as written, except emails, which are compared ignoring case."""
    i = (i or "").strip()
    return i.lower() if "@" in i else i


def _norm_name(n):
    return re.sub(r"\s+", " ", (n or "").lower()).strip()


# ---------------------------------------------------------------- reading files

def _open_files(data_dir, pattern):
    """Yield (name, text) for every file matching the pattern, inside a zip if given as 'x.zip:inner'."""
    if ":" in pattern and pattern.split(":", 1)[0].lower().endswith(".zip"):
        zip_part, inner = pattern.split(":", 1)
        for zpath in sorted(data_dir.glob(zip_part)):
            with zipfile.ZipFile(zpath) as z:
                for n in sorted(z.namelist()):
                    if fnmatch.fnmatch(n, inner) or fnmatch.fnmatch(n.split("/")[-1], inner):
                        yield f"{zpath.name}:{n}", z.read(n).decode("utf-8-sig", errors="replace")
        return
    for p in sorted(data_dir.glob(pattern)):
        if p.is_file():
            yield p.name, p.read_text(encoding="utf-8-sig", errors="replace")


def _rows_from_text(text, spec):
    fmt = spec.get("format") or ("json" if spec["file"].endswith(".json") else
                                 "jsonl" if spec["file"].endswith(".jsonl") else "csv")
    if fmt == "json":
        obj = json.loads(text)
        if spec.get("records"):
            for key in spec["records"].split("."):
                obj = obj[key]
        return [r for r in (obj if isinstance(obj, list) else [obj]) if isinstance(r, dict)]
    if fmt == "jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    lines = text.splitlines()
    wanted = set()
    for v in spec.get("columns", {}).values():
        wanted |= {v["column"]} if isinstance(v, dict) else set(v) if isinstance(v, list) else {v}
    wanted.discard(None)
    wanted.discard("")
    start = 0
    if wanted:   # find the header row, even when notes come first
        for i, line in enumerate(lines[:30]):
            cells = next(csv.reader([line], delimiter=spec.get("delimiter", ",")), [])
            if wanted & {c.strip() for c in cells}:
                start = i
                break
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])), delimiter=spec.get("delimiter", ","))
    return [{(k or "").strip(): v for k, v in row.items()} for row in reader]


def _specs(section):
    return section if isinstance(section, list) else [section]


def _value(row, spec, key):
    if key in spec.get("fixed", {}):
        return str(spec["fixed"][key])
    col = spec.get("columns", {}).get(key)
    if isinstance(col, dict):   # {"column": ..., "pattern": ...}: keep the part the pattern's group captures
        v = str(row.get(col.get("column"), "") or "").strip()
        m = re.search(col["pattern"], v) if col.get("pattern") and v else None
        return (m.group(1) if m and m.groups() else m.group(0) if m else v).strip()
    if isinstance(col, list):   # several columns joined, e.g. first and last name
        return " ".join(str(row.get(c) or "").strip() for c in col if str(row.get(c) or "").strip())
    v = row.get(col) if col else None
    if isinstance(v, (dict, list)):
        v = json.dumps(v)
    return (str(v) if v is not None else "").strip()


def _matches(row, where):
    for col, want in (where or {}).items():
        have = str(row.get(col, "")).strip().lower()
        wants = [str(w).lower() for w in (want if isinstance(want, list) else [want])]
        if have not in wants:
            return False
    return True


def read_section(data_dir, section, issues):
    """Every row of every file in a section, as (spec, row) pairs."""
    out = []
    for spec in _specs(section):
        found = False
        for name, text in _open_files(data_dir, spec["file"]):
            found = True
            try:
                rows = _rows_from_text(text, spec)
            except (ValueError, KeyError, csv.Error) as err:
                issues.setdefault("files_unreadable", []).append(f"{name}: {type(err).__name__}")
                continue
            out += [(spec, r) for r in rows if _matches(r, spec.get("where"))]
        if not found:
            issues.setdefault("files_missing", []).append(spec["file"])
    return out


# ---------------------------------------------------------------- one source

def load_source(data_dir, mapping, source_name=""):
    data_dir = Path(data_dir)
    issues = {"amounts_unreadable": 0, "times_missing": 0, "times_estimated_from_arrival": 0,
              "arrived_late": 0, "unknown_event_types": {}, "duplicates_merged": 0,
              "out_of_order_rows": 0}
    shared_types = mapping.get("types", {})

    # accounts, and events made from snapshot rows
    accounts, snapshot_events = {}, []
    for spec, row in read_section(data_dir, mapping.get("accounts", []), issues):
        a = Account(**{k: _value(row, spec, k) for k in ACCOUNT_FIELDS})
        a.type = a.type.lower() or "person"
        a.id = _norm_id(a.id) or _norm_email(a.email) or _norm_handle(a.handle) or _norm_name(a.name)
        a.company_id = _norm_id(a.company_id)
        if not a.id:
            issues["accounts_without_id"] = issues.get("accounts_without_id", 0) + 1
            continue
        company = _value(row, spec, "company_name")
        if company and not a.company_id:   # a company named on a person's row becomes an account too
            cid = "company:" + _norm_name(company)
            a.company_id = cid
            if cid not in accounts:
                accounts[cid] = Account(id=cid, type="company", name=company, first_seen=a.first_seen,
                                        added_via=a.added_via)
        if a.id in accounts:   # the same id twice in one source: keep what is filled in
            old = accounts[a.id]
            for k in ACCOUNT_FIELDS[2:]:
                if not getattr(old, k) and getattr(a, k):
                    setattr(old, k, getattr(a, k))
        else:
            accounts[a.id] = a
        for rule in spec.get("events", []):
            if not _matches(row, rule.get("when")):
                continue
            t = parse_time(row.get(rule["time"]), spec.get("date_format"))
            if t is None:
                continue
            amount = str(rule["fixed_amount"]) if "fixed_amount" in rule else row.get(rule.get("amount", ""), "")
            times = [t]
            if rule.get("repeat") == "monthly":   # a plan that is still running: one event a month
                until = parse_time(row.get(rule.get("until", "")), spec.get("date_format")) or datetime.now()
                times, m = [], 0
                while True:
                    y, mo = divmod(t.month - 1 + m, 12)
                    nxt = t.replace(year=t.year + y, month=mo + 1, day=min(t.day, 28))
                    if nxt > until:
                        break
                    times.append(nxt)
                    m += 1
            for when in times:
                snapshot_events.append({"id": f"{a.id}:{rule['type']}:{when.isoformat()}", "account_id": a.id,
                                        "time": when, "type": rule["type"], "amount": amount,
                                        "text": row.get(rule.get("text", ""), "") or rule.get("fixed_text", "")})

    # within one source: the same name and email before the @ is one person signing up twice
    canonical, seen = {}, {}
    for a in sorted(accounts.values(), key=lambda x: (x.first_seen or "9999", x.id)):
        key = None
        if a.type == "person" and a.email and a.name:
            key = (_norm_name(a.name), _norm_email(a.email).split("@")[0])
        if key and key in seen:
            keep = seen[key]
            canonical[a.id] = keep
            accounts[keep].merged_ids.append(a.id)
            issues["duplicates_merged"] += 1
        else:
            canonical[a.id] = a.id
            if key:
                seen[key] = a.id
    for dup in [i for i, c in canonical.items() if i != c]:
        del accounts[dup]

    # events
    events, last_time = [], None
    for spec, row in read_section(data_dir, mapping.get("events", []), issues):
        types = {**shared_types, **spec.get("types", {})}
        raw_type = _value(row, spec, "type").lower()
        kind = types.get(raw_type)
        if kind is None:
            kind = "other"
            issues["unknown_event_types"][raw_type] = issues["unknown_event_types"].get(raw_type, 0) + 1
        t = parse_time(_value(row, spec, "time"), spec.get("date_format"))
        arrived = parse_time(_value(row, spec, "fallback_time"), spec.get("date_format"))
        estimated = False
        if t is None:
            issues["times_missing"] += 1
            if arrived is None:
                continue
            t, estimated = arrived, True
            issues["times_estimated_from_arrival"] += 1
        elif arrived and (arrived - t).days >= 1:
            issues["arrived_late"] += 1
        if last_time and t < last_time:
            issues["out_of_order_rows"] += 1
        last_time = t
        raw_amount = _value(row, spec, "amount")
        amount = parse_amount(raw_amount)
        if raw_amount and amount is None:
            issues["amounts_unreadable"] += 1
        if kind == "payment" and amount is None:
            issues["amounts_unreadable"] += 1
        rh = _value(row, spec, "reply_hours")
        acc_id = _norm_id(_value(row, spec, "account_id"))
        events.append(Event(id=_value(row, spec, "id") or f"{source_name}e{len(events)}",
                            account_id=canonical.get(acc_id, acc_id), time=t,
                            source=(_value(row, spec, "source") or source_name).lower(), kind=kind,
                            raw_type=raw_type, ref=_value(row, spec, "ref"), amount=amount,
                            text=_value(row, spec, "text"), reply_hours=float(rh) if rh else None,
                            time_estimated=estimated))
    ev_types = {}
    for spec in _specs(mapping.get("events", [])):
        ev_types.update(spec.get("types", {}))
    for s in snapshot_events:
        kind = {**shared_types, **ev_types}.get(s["type"].lower(), "other")
        events.append(Event(id=s["id"], account_id=canonical.get(s["account_id"], s["account_id"]), time=s["time"],
                            source=source_name or "snapshot", kind=kind, raw_type=s["type"].lower(),
                            amount=parse_amount(s["amount"]), text=s["text"] or ""))
    events.sort(key=lambda e: e.time)

    # record (actions taken and what happened)
    record = []
    for spec, row in read_section(data_dir, mapping.get("record", []), issues):
        r = {k: _value(row, spec, k) for k in {**spec.get("columns", {}), **spec.get("fixed", {})}}
        r["account_id"] = _norm_id(r.get("account_id", ""))
        r["account_id"] = canonical.get(r["account_id"], r["account_id"])
        record.append(r)

    relationships = []
    for spec, row in read_section(data_dir, mapping.get("relationships", []), issues):
        r = {k: _value(row, spec, k) for k in {**spec.get("columns", {}), **spec.get("fixed", {})}}
        f, t = _norm_id(r.get("from", "")), _norm_id(r.get("to", ""))
        r["from"], r["to"] = canonical.get(f, f), canonical.get(t, t)
        relationships.append(r)

    feeds = {}
    for name in FEEDS:
        if name not in mapping:
            continue
        rows = []
        for spec, row in read_section(data_dir, mapping[name], issues):
            r = {k: _value(row, spec, k) for k in {**spec.get("columns", {}), **spec.get("fixed", {})}}
            r["time"] = parse_time(r.get("time"), spec.get("date_format"))
            if r["time"] is None:
                issues["feed_rows_without_time"] = issues.get("feed_rows_without_time", 0) + 1
                continue
            if r.get("account_id"):
                r["account_id"] = canonical.get(_norm_id(r["account_id"]), _norm_id(r["account_id"]))
            if not r.get("id"):
                r["id"] = f"{source_name}{name}{len(rows)}"
            rows.append(r)
        rows.sort(key=lambda r: r["time"])
        feeds[name] = rows

    target = {}
    if "target" in mapping and (data_dir / mapping["target"]["file"]).exists():
        target = json.loads((data_dir / mapping["target"]["file"]).read_text())
    return Data(accounts, events, record, relationships, target, issues, feeds)


# ---------------------------------------------------------------- many sources

def _prefix(data, name):
    """Give every id in one source its source's name, so two sources can't collide."""
    p = f"{name}:"
    ren = {}
    for a in data.accounts.values():
        ren[a.id] = "self" if a.type == "self" else p + a.id
    accounts = {}
    for a in data.accounts.values():
        a.id = ren[a.id]
        a.company_id = ren.get(a.company_id, p + a.company_id if a.company_id else "")
        a.merged_ids = [p + m for m in a.merged_ids]
        if a.id in accounts:   # one business, one own account
            continue
        accounts[a.id] = a
    data.accounts = accounts

    def acc(x):
        return ren.get(x, p + x if x else "")

    for e in data.events:
        e.id, e.account_id, e.ref = p + e.id, acc(e.account_id), (p + e.ref if e.ref else "")
    for r in data.record:
        r["account_id"] = acc(r.get("account_id", ""))
    for r in data.relationships:
        r["from"], r["to"] = acc(r.get("from", "")), acc(r.get("to", ""))
    for name, rows in data.feeds.items():
        for r in rows:
            r["id"] = p + r["id"]
            if r.get("account_id"):
                r["account_id"] = acc(r["account_id"])
    return data


def _match_across(accounts, issues):
    """Merge the same person across sources; flag same-name-only pairs. Returns old id -> kept id."""
    canonical = {i: i for i in accounts}
    by_email, by_handle, by_name = {}, {}, {}

    def root(i):
        while canonical[i] != i:
            i = canonical[i]
        return i

    def merge(keep, other, why):
        keep, other = root(keep), root(other)
        if keep == other:
            return
        a, b = accounts[keep], accounts[other]
        if (b.first_seen or "9999") < (a.first_seen or "9999"):
            keep, other, a, b = other, keep, b, a
        for k in ACCOUNT_FIELDS[2:]:
            if not getattr(a, k) and getattr(b, k):
                setattr(a, k, getattr(b, k))
        a.merged_ids += [b.id] + b.merged_ids
        canonical[other] = keep
        issues["matched_across_sources"] = issues.get("matched_across_sources", 0) + 1
        issues.setdefault("matched_by", {})
        issues["matched_by"][why] = issues["matched_by"].get(why, 0) + 1

    for a in sorted(accounts.values(), key=lambda x: (x.first_seen or "9999", x.id)):
        if a.type not in ("person", "agent"):
            continue
        e, h = _norm_email(a.email), _norm_handle(a.handle)
        if e and e in by_email:
            merge(by_email[e], a.id, "email")
        elif h and h in by_handle:
            merge(by_handle[h], a.id, "profile link or handle")
        else:
            if e:
                by_email[e] = a.id
            if h:
                by_handle[h] = a.id
    possible = []
    for a in accounts.values():
        if a.type != "person" or root(a.id) != a.id:
            continue
        n = _norm_name(a.name)
        if len(n.split()) < 2:
            continue
        src = a.id.split(":", 1)[0]
        other = by_name.get(n)
        if other and other.split(":", 1)[0] != src:
            possible.append([other, a.id])
        else:
            by_name.setdefault(n, a.id)
    if possible:
        issues["possible_same_person"] = possible[:200]
    return {i: root(i) for i in canonical}


def combine(sources, target=None):
    """sources: list of (name, Data). One Data, ids prefixed, people matched across sources."""
    if len(sources) == 1 and target is None:
        return sources[0][1]
    issues = {"sources": [n for n, _ in sources]}
    accounts, events, record, relationships, feeds = {}, [], [], [], {}
    for name, d in sources:
        d = _prefix(d, name)
        for k, v in d.issues.items():
            if v:
                issues.setdefault("by_source", {}).setdefault(name, {})[k] = v
        for i, a in d.accounts.items():
            if i in accounts:      # "self" in several sources: one account
                continue
            accounts[i] = a
        events += d.events
        record += d.record
        relationships += d.relationships
        for f, rows in d.feeds.items():
            feeds.setdefault(f, []).extend(rows)
        target = target or d.target
    canon = _match_across(accounts, issues)
    for old, keep in canon.items():
        if old != keep:
            accounts.pop(old, None)
    for a in accounts.values():
        a.company_id = canon.get(a.company_id, a.company_id)
    for e in events:
        e.account_id = canon.get(e.account_id, e.account_id)
    for r in record:
        r["account_id"] = canon.get(r["account_id"], r["account_id"])
    for r in relationships:
        r["from"], r["to"] = canon.get(r["from"], r["from"]), canon.get(r["to"], r["to"])
    for rows in feeds.values():
        for r in rows:
            if r.get("account_id"):
                r["account_id"] = canon.get(r["account_id"], r["account_id"])
        rows.sort(key=lambda r: r["time"])
    events.sort(key=lambda e: e.time)
    # totals across sources, in the same shape one source gives
    for name, _ in sources:
        for k, v in issues.get("by_source", {}).get(name, {}).items():
            if isinstance(v, int):
                issues[k] = issues.get(k, 0) + v
    issues["duplicates_merged"] = issues.get("duplicates_merged", 0) + issues.get("matched_across_sources", 0)
    return Data(accounts, events, record, relationships, target or {}, issues, feeds)


def load(data_dir, mapping_path):
    """One source (a mapping file), or many (a sources file with a "sources" list)."""
    data_dir, cfg = Path(data_dir), json.loads(Path(mapping_path).read_text())
    if "sources" not in cfg:
        return load_source(data_dir, cfg)
    base = Path(mapping_path).parent
    loaded = []
    for s in cfg["sources"]:
        mpath = Path(s["mapping"])
        mpath = mpath if mpath.is_absolute() else base / mpath
        loaded.append((s["name"], load_source(data_dir / s.get("data", ""), json.loads(mpath.read_text()), s["name"])))
    target = json.loads((data_dir / cfg["target"]).read_text()) if cfg.get("target") else None
    return combine(loaded, target)

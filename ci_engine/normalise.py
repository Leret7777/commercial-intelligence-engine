"""Data in: read any source through its mapping and turn it into the standard shape.

The engine never reads a platform's columns directly. A mapping file says which
column means what; this module does the cleaning that every source needs:
amounts in mixed formats, missing or late times, unknown event types,
out-of-order rows and the same person appearing twice.
"""
import csv
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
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


def parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _pick(row, columns, key):
    col = columns.get(key)
    return (row.get(col) or "").strip() if col else ""


def _dedupe_key(acc):
    """Same person: same name ignoring case, and same email before the @ ignoring case."""
    if acc.type != "person" or not acc.email or not acc.name:
        return None
    local = acc.email.lower().split("@")[0]
    name = re.sub(r"\s+", " ", acc.name.lower()).strip()
    return (name, local)


def load(data_dir, mapping_path):
    data_dir, mapping = Path(data_dir), json.loads(Path(mapping_path).read_text())
    issues = {"amounts_unreadable": 0, "times_missing": 0, "times_estimated_from_arrival": 0,
              "arrived_late": 0, "unknown_event_types": {}, "duplicates_merged": 0,
              "out_of_order_rows": 0}

    # accounts
    m = mapping["accounts"]
    accounts = {}
    for row in _read_csv(data_dir / m["file"]):
        a = Account(**{k: _pick(row, m["columns"], k) for k in
                       ["id", "type", "name", "email", "handle", "company_id", "industry", "size",
                        "funding", "hiring", "crm_stage", "first_seen", "added_via"]})
        a.type = a.type.lower() or "person"
        accounts[a.id] = a

    # merge duplicates: keep the earliest-seen account, point the others at it
    canonical, seen = {}, {}
    for a in sorted(accounts.values(), key=lambda x: (x.first_seen or "9999", x.id)):
        key = _dedupe_key(a)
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
    m = mapping["events"]
    types = m.get("types", {})
    events, last_time = [], None
    for row in _read_csv(data_dir / m["file"]):
        raw_type = _pick(row, m["columns"], "type").lower()
        kind = types.get(raw_type)
        if kind is None:
            kind = "other"
            issues["unknown_event_types"][raw_type] = issues["unknown_event_types"].get(raw_type, 0) + 1
        t = parse_time(_pick(row, m["columns"], "time"))
        arrived = parse_time(_pick(row, m["columns"], "fallback_time"))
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
        raw_amount = _pick(row, m["columns"], "amount")
        amount = parse_amount(raw_amount)
        if raw_amount and amount is None:
            issues["amounts_unreadable"] += 1
        if kind == "payment" and amount is None:
            issues["amounts_unreadable"] += 1
        rh = _pick(row, m["columns"], "reply_hours")
        acc_id = canonical.get(_pick(row, m["columns"], "account_id"), _pick(row, m["columns"], "account_id"))
        events.append(Event(id=_pick(row, m["columns"], "id"), account_id=acc_id, time=t,
                            source=_pick(row, m["columns"], "source").lower(), kind=kind,
                            raw_type=raw_type, ref=_pick(row, m["columns"], "ref"), amount=amount,
                            text=_pick(row, m["columns"], "text"),
                            reply_hours=float(rh) if rh else None, time_estimated=estimated))
    events.sort(key=lambda e: e.time)

    # record (actions taken and what happened)
    record = []
    if "record" in mapping and (data_dir / mapping["record"]["file"]).exists():
        m = mapping["record"]
        for row in _read_csv(data_dir / m["file"]):
            r = {k: _pick(row, m["columns"], k) for k in m["columns"]}
            r["account_id"] = canonical.get(r["account_id"], r["account_id"])
            record.append(r)

    relationships = []
    if "relationships" in mapping and (data_dir / mapping["relationships"]["file"]).exists():
        m = mapping["relationships"]
        for row in _read_csv(data_dir / m["file"]):
            r = {k: _pick(row, m["columns"], k) for k in m["columns"]}
            r["from"], r["to"] = canonical.get(r["from"], r["from"]), canonical.get(r["to"], r["to"])
            relationships.append(r)

    feeds = {}
    for name in FEEDS:
        if name not in mapping or not (data_dir / mapping[name]["file"]).exists():
            continue
        m, rows = mapping[name], []
        for row in _read_csv(data_dir / m["file"]):
            r = {k: _pick(row, m["columns"], k) for k in m["columns"]}
            r["time"] = parse_time(r.get("time"))
            if r["time"] is None:
                issues["feed_rows_without_time"] = issues.get("feed_rows_without_time", 0) + 1
                continue
            if r.get("account_id"):
                r["account_id"] = canonical.get(r["account_id"], r["account_id"])
            rows.append(r)
        rows.sort(key=lambda r: r["time"])
        feeds[name] = rows

    target = json.loads((data_dir / mapping["target"]["file"]).read_text())
    return Data(accounts, events, record, relationships, target, issues, feeds)

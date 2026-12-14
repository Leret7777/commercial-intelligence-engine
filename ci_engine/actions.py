"""Codify every action into one log: what the business does and what everyone else does.

Every row is one action with the same shape, whoever took it:
  who      "self" for the business, otherwise the account id
  kind     post, comment, like, share, read, open, pay, cancel, message, ...
  size     "macro" for big, hard-to-reverse actions (publishing, paying, cancelling, writing
           to you), "micro" for small frequent ones (a like, an open, a read)
  about    what the action is about, in a few words. Taken from the data when it says so;
           a reaction to a post is about what the post is about; otherwise a model reads the
           text and names it (see label_missing)
  on       what it reacts to, if anything (a post id)
  time, platform, text

This is the code teaching the model what each action means, once, the same way every time.
"""
from dataclasses import dataclass, field
from datetime import datetime

MACRO_KINDS = {"post", "payment", "cancel", "conversation"}
EVENT_KIND_NAMES = {"payment": "payment", "cancel": "cancel", "conversation": "conversation"}


@dataclass
class Action:
    who: str
    kind: str
    size: str
    about: str
    time: datetime
    platform: str = ""
    on: str = ""
    text: str = ""
    toward: str = ""   # for the business's reactions: whose post it reacted to
    id: str = ""


def _size(kind):
    return "macro" if kind in MACRO_KINDS else "micro"


def build(data):
    """One time-ordered list of Actions from every source the data holds."""
    out = []
    own_posts = data.feeds.get("own_posts", [])
    about_post = {p["id"]: p.get("about", "") for p in own_posts}
    for p in own_posts:
        out.append(Action("self", "post", "macro", p.get("about", ""), p["time"], p.get("platform", ""),
                          text=p.get("text", ""), id=p["id"]))
    for a in data.feeds.get("own_activity", []):
        kind = (a.get("kind") or "other").lower()
        out.append(Action("self", kind, _size(kind), a.get("about", ""), a["time"], a.get("platform", ""),
                          toward=a.get("account_id", "")))
    for p in data.feeds.get("audience_posts", []):
        out.append(Action(p["account_id"], "post", "macro", p.get("about", ""), p["time"], p.get("platform", ""),
                          text=p.get("text", ""), id=p["id"]))
        reaction = (p.get("own_reaction") or "").lower()
        if reaction:
            kind = {"liked": "like", "commented": "comment"}.get(reaction, reaction)
            out.append(Action("self", kind, _size(kind), p.get("about", ""), p["time"], p.get("platform", ""),
                              on=p["id"], toward=p["account_id"]))
    for e in data.events:
        kind = e.raw_type if e.kind in ("engage", "attention", "research") else EVENT_KIND_NAMES.get(e.kind, e.kind)
        out.append(Action(e.account_id, kind, _size(kind), about_post.get(e.ref, ""), e.time, e.source,
                          on=e.ref if e.ref in about_post else "", text=e.text or "", id=e.id))
    out.sort(key=lambda a: a.time)
    return out


LABEL_INSTRUCTIONS = """Say what each piece of text is about, in two to four plain words.
Reuse a label from the known list when it fits; make a new one only when none does.
Reply with JSON only: {"labels": {"<id>": "<label>", ...}}"""


def label_missing(actions, ask, known=None, batch=40, cache=None):
    """Name what unlabelled actions with text are about, using the plugged-in model.
    Each text is read once: answers are kept in `cache` (text -> label) for the next run.
    Without a model, unlabelled actions stay unlabelled and are counted, not guessed."""
    import json
    cache = {} if cache is None else cache
    todo = [a for a in actions if not a.about and a.text.strip()]
    for a in todo:
        if a.text in cache:
            a.about = cache[a.text]
    todo = [a for a in todo if not a.about]
    if ask is None:
        return {"unlabelled": len(todo)}
    known = sorted(known or {a.about for a in actions if a.about})
    done = 0
    for i in range(0, len(todo), batch):
        chunk = {str(j): a.text[:500] for j, a in enumerate(todo[i:i + batch])}
        prompt = "Known labels: " + json.dumps(known) + "\n\nTexts: " + json.dumps(chunk)
        try:
            raw = ask(prompt, system=LABEL_INSTRUCTIONS)
            labels = json.loads(raw[raw.index("{"):raw.rindex("}") + 1]).get("labels", {})
        except Exception:
            continue
        for j, a in enumerate(todo[i:i + batch]):
            label = str(labels.get(str(j), "")).strip().lower()
            if 0 < len(label.split()) <= 5:
                a.about = cache[a.text] = label
                done += 1
    return {"labelled_by_model": done, "unlabelled": len(todo) - done}

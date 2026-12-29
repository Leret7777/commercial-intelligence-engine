"""Where the o11 records live: purchases, the operations o11 sent, and buyer passes already used.

o11 can give a buyer their money back if a purchase that started can't be found later, so these records
must survive restarts and must change in one step. Two backends with the same small interface:

  SQLite     for tests and a single machine (O11_STORE=sqlite:/path/to/file.sqlite)
  Firestore  for Cloud Run, where the container's own disk is wiped on restart (O11_STORE=firestore)

store.run(work) runs work(tx) as one transaction and retries it if another request changed the same
records first. Inside, tx.get(kind, id) reads a record (a dict, or None) and tx.put(kind, id, record)
writes one. Read everything before writing: Firestore requires it, and it keeps work easy to retry.
"""
import json
import os
import sqlite3
import threading
from contextlib import closing


class SQLiteStore:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        with closing(self._connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS record (kind TEXT NOT NULL, id TEXT NOT NULL, doc TEXT NOT NULL, "
                       "PRIMARY KEY (kind, id))")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def run(self, work):
        with self._lock, closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            tx = _SQLiteTx(db)
            try:
                result = work(tx)
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
            return result


    def all(self, kind):
        with self._lock, closing(self._connect()) as db:
            return {id: json.loads(doc) for id, doc in db.execute("SELECT id, doc FROM record WHERE kind = ?", (kind,))}


class _SQLiteTx:
    def __init__(self, db):
        self.db = db

    def get(self, kind, id):
        row = self.db.execute("SELECT doc FROM record WHERE kind = ? AND id = ?", (kind, id)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, kind, id, doc):
        self.db.execute("INSERT INTO record (kind, id, doc) VALUES (?, ?, ?) ON CONFLICT (kind, id) DO UPDATE SET doc = excluded.doc",
                        (kind, id, json.dumps(doc)))


class FirestoreStore:
    """Each kind is a collection prefixed with o11_. Uses the service's own Google identity."""

    def __init__(self, project=None, database=None):
        from google.cloud import firestore   # only needed on Cloud Run
        self._fs = firestore
        self.client = firestore.Client(project=project, database=database or "(default)")

    def run(self, work):
        fs, client = self._fs, self.client

        @fs.transactional
        def step(transaction):
            tx = _FirestoreTx(client, transaction)
            result = work(tx)
            tx.flush()
            return result

        return step(client.transaction(max_attempts=5))


    def all(self, kind):
        return {snap.id: snap.to_dict() for snap in self.client.collection(f"o11_{kind}").stream()}


class _FirestoreTx:
    def __init__(self, client, transaction):
        self.client, self.transaction, self.writes = client, transaction, []

    def _ref(self, kind, id):
        return self.client.collection(f"o11_{kind}").document(id)

    def get(self, kind, id):
        snap = self._ref(kind, id).get(transaction=self.transaction)
        return snap.to_dict() if snap.exists else None

    def put(self, kind, id, doc):
        self.writes.append((self._ref(kind, id), doc))   # written together when the work finishes

    def flush(self):
        for ref, doc in self.writes:
            self.transaction.set(ref, doc)


_store = None


def store():
    """The store named by O11_STORE, made once."""
    global _store
    if _store is None:
        setting = os.environ.get("O11_STORE", "sqlite:o11-store.sqlite")
        if setting == "firestore":
            _store = FirestoreStore(database=os.environ.get("O11_FIRESTORE_DATABASE"))
        elif setting.startswith("sqlite:"):
            _store = SQLiteStore(setting[len("sqlite:"):])
        else:
            raise SystemExit("O11_STORE must be firestore or sqlite:/path/to/file")
    return _store


def reset_for_tests():
    global _store
    _store = None

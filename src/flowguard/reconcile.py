"""Synthetic R4 reference projection. Local immutable IDs in a dedicated store only."""
import re

from flowguard.store import EventStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS resource_links (
    source TEXT NOT NULL REFERENCES events(idempotency_key),
    target TEXT NOT NULL,
    PRIMARY KEY (source, target)
);
CREATE INDEX IF NOT EXISTS links_target ON resource_links(target);
"""
ID = re.compile(r"[A-Za-z0-9.-]{1,64}")
TARGETS = {"Patient": {}, "Encounter": {"subject": "Patient"},
           "Observation": {"subject": "Patient", "encounter": "Encounter"}}


class ReferenceStore(EventStore):
    """SQLite projection for a limited Patient/Encounter/Observation example."""

    def __init__(self, path=":memory:"):
        super().__init__(path)
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)

    def ingest(self, resource):
        kind, identifier = resource.get("resourceType"), resource.get("id")
        if kind not in TARGETS or not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise ValueError("unsupported resource kind or id")
        for field in ("subject", "encounter"):
            if field not in resource:
                continue
            obj = resource[field]
            target = obj.get("reference") if isinstance(obj, dict) else None
            expected = TARGETS[kind].get(field)
            if not expected or not isinstance(target, str) or not target.startswith(expected + "/") or not ID.fullmatch(target.split("/", 1)[1]):
                raise ValueError(f"invalid local reference in {field}")
        return self.accept(f"{kind}/{identifier}", resource)

    def _project(self, key, payload):
        for field in TARGETS[payload["resourceType"]]:
            if field in payload:
                self._execute("INSERT INTO resource_links VALUES (?, ?) ON CONFLICT DO NOTHING",
                              (key, payload[field]["reference"]))

    def links(self, unresolved=False):
        query = "SELECT source, target FROM resource_links"
        if unresolved:
            query += " WHERE NOT EXISTS (SELECT 1 FROM events WHERE idempotency_key = target)"
        with self._transaction(write=False):
            return set(self._execute(query).fetchall())

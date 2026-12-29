"""Event history in MongoDB, one document per event, for reading. SQL stays the source of truth.

The steps of an event are few (attempts are capped) and always read together, so they are embedded. An older copy
never replaces a newer one: the write applies only when it holds more steps than the stored document.
"""
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from flowguard.store import EventStore


class History:
    def __init__(self, url: str, database: str = "flowguard"):
        self.events = MongoClient(url, tz_aware=True)[database].events
        self.events.create_index([("status", ASCENDING), ("updated", DESCENDING)])

    def copy(self, store: EventStore, event_id: str) -> bool:
        """Returns False when a copy with the same or more steps is already there."""
        event = store.get(event_id)
        steps = event["audit"]
        document = {"status": event["status"], "updated": steps[-1]["at"], "count": len(steps), "steps": steps}
        try:
            self.events.replace_one({"_id": event_id, "count": {"$lt": len(steps)}}, document, upsert=True)
        except DuplicateKeyError:
            return False
        return True

    def behind(self, store: EventStore, since: float) -> list[str]:
        """Events that changed after since and have fewer steps here than in SQL."""
        counts = store.audit_counts(since)
        found = self.events.find({"_id": {"$in": list(counts)}}, {"count": 1})
        copied = {row["_id"]: row["count"] for row in found}
        return [event_id for event_id, count in counts.items() if copied.get(event_id, 0) < count]

    def recent(self, status: str, limit: int = 50) -> list[dict]:
        return list(self.events.find({"status": status}).sort("updated", DESCENDING).limit(limit))

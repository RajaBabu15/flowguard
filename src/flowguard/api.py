import time
from typing import Callable

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

from flowguard.abuse import Attempt, RetryAbuseDetector
from flowguard.store import EventStore, _hash as payload_hash, InvalidReview, KeyReusedWithDifferentPayload, NotReviewable, UnknownEvent


class ReviewBody(BaseModel):
    reviewer: str
    action: str
    reason: str
    category: str | None = None


def create_app(store: EventStore | None = None, detector: RetryAbuseDetector | None = None,
               enforce: bool = False, wake: Callable[[str], object] | None = None) -> FastAPI:
    """Abuse signals are recorded at GET /abuse/signals. With enforce=False (shadow mode) nothing is rejected.

    wake is called after a new event is committed and the response is sent, for example create_tasks(...).wake.
    """
    store = store or EventStore()
    detector = detector or RetryAbuseDetector()
    app = FastAPI(title="flowguard")
    app.state.signals = []

    @app.post("/events", status_code=202)
    def post_event(request: Request, payload: dict, background: BackgroundTasks,
                   idempotency_key: str = Header(min_length=1, max_length=200)):
        client = request.client.host if request.client else "unknown"
        digest = payload_hash(payload)
        try:
            accepted = store.accept(idempotency_key, payload)
        except KeyReusedWithDifferentPayload:
            app.state.signals += detector.observe(Attempt(client, time.time(), digest, idempotency_key, failed=True))
            raise HTTPException(status_code=409, detail="idempotency key was already used with a different body")
        signals = detector.observe(Attempt(client, time.time(), digest, idempotency_key, failed=False))
        app.state.signals += signals
        if enforce and signals:
            raise HTTPException(status_code=429, detail="retry abuse: " + signals[0].name)
        if wake and not accepted.replayed:
            background.add_task(wake, accepted.event_id)  # after the response, so a slow broker cannot delay it
        return {"event_id": accepted.event_id, "replayed": accepted.replayed}

    @app.get("/abuse/signals")
    def abuse_signals():
        return [vars(s) for s in app.state.signals[-200:]]

    @app.get("/events/{event_id}")
    def get_event(event_id: str):
        event = store.get(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="no such event")
        return event

    @app.post("/events/{event_id}/review")
    def review_event(event_id: str, body: ReviewBody):
        try:
            return store.review(event_id, body.reviewer, body.action, body.reason, time.time(), body.category)
        except UnknownEvent:
            raise HTTPException(status_code=404, detail="no such event")
        except NotReviewable as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except InvalidReview as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    return app

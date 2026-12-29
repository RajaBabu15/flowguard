"""Celery workers woken by RabbitMQ. The database decides what runs; a message only says "look now".

A repeated message finds nothing to claim. A lost message, or a worker killed in the middle, is found again by
sweep, because the event is still pending or its lease runs out. History copies are safe to repeat.
"""
import logging
import queue
import threading
import time
from typing import Callable

from celery import Celery
from kombu.exceptions import OperationalError

from flowguard.history import History
from flowguard.store import EventStore
from flowguard.worker import Worker

log = logging.getLogger(__name__)


def create_tasks(broker: str, store: Callable[[], EventStore], system: Callable, history: Callable[[], History] | None = None,
                 *, sweep_seconds: float = 5.0, **worker_options) -> Celery:
    """The factories run once in each worker process, so a fork never shares a database connection."""
    app = Celery("flowguard", broker=broker)
    app.conf.update(
        task_default_queue="flowguard",
        task_ignore_result=True,
        task_acks_late=True,  # a killed worker's message goes back to the queue
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,  # do not park messages behind a slow event
        broker_transport_options={"confirm_publish": True},
        broker_connection_retry_on_startup=True,
        beat_schedule={"sweep": {"task": "flowguard.sweep", "schedule": sweep_seconds}},
    )
    made = {}

    def once(name, factory):
        if name not in made:
            made[name] = factory()
        return made[name]

    def copy(event_id):
        if history:
            once("history", history).copy(once("store", store), event_id)

    @app.task(name="flowguard.work")
    def work():
        worker = once("worker", lambda: Worker(once("store", store), system(), **worker_options))
        status = worker.run_once()
        if status is None:
            return
        copy(worker.event_id)
        if status == "retry":
            work.apply_async(countdown=worker.retry_in)

    @app.task(name="flowguard.sweep")
    def sweep():
        db = once("store", store)
        with app.connection_for_write() as connection:
            waiting = connection.default_channel.queue_declare("flowguard", passive=True).message_count
        for _ in range(db.ready(time.time()) - waiting):  # never more messages than events that need one
            work.delay()
        if history:
            for event_id in once("history", history).behind(db, since=time.time() - 60 * sweep_seconds):
                copy(event_id)

    app.wake = Waker(work)
    return app


class Waker:
    """Sends "look now" messages from one thread of its own, so a request never waits for the broker.

    The event is already stored and a message is only a hint. When the broker is dead or hangs, the waiting
    hints are dropped and sweep finds the events later.
    """

    def __init__(self, task, limit: int = 10_000):
        self.task, self.hints, self.starting, self.thread = task, queue.Queue(limit), threading.Lock(), None

    def __call__(self, event_id: str | None = None) -> bool:
        """True when the hint is waiting to be sent, which does not promise that it arrives."""
        try:
            self.hints.put_nowait(event_id)
        except queue.Full:
            return False
        with self.starting:  # started on first use: a thread made earlier would not survive a fork
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._send, name="flowguard-waker", daemon=True)
                self.thread.start()
        return True

    def _send(self):
        while True:
            self.hints.get()
            try:
                self.task.apply_async(retry=False)
            except OperationalError:
                log.warning("broker unavailable, leaving events for sweep")
                with self.hints.mutex:
                    self.hints.queue.clear()

"""The steps of a module generation already done, kept on its job (alembic 0051).

A module makes 14 to 25 model calls in sequence and is written only once all of them are done. A
run stopped part way, by scaling in, a deployment, a crash or a failed step, used to start over
and pay for every call again. Each finished step is now written to the job as JSON, committed at
once, and a later run of the same job reads it back and starts at the first step not done.
"""
import time
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from app import timing
from app.jobs.queue import hold
from app.llm import gateway
from app.models import Job


@contextmanager
def capture_step():
    with gateway.capture_models(inherit=True) as models, timing.capture_timings(inherit=True) as spans:
        yield {"models": models, "spans": spans}


class Checkpoint:
    """Commit a finished step and its provenance together, while the claim is still held."""

    def __init__(self, db: Session, job: Job):
        self._db = db
        self._job = job
        current = db.get(Job, job.id)
        self._steps: dict[str, Any] = dict(current.checkpoint or {}) if current is not None else {}
        self._accounted_steps: set[str] = set()
        self.prior_seconds = self._steps.get("_elapsed_seconds", 0.0)
        self._started_at = time.perf_counter()

    def get(self, step: str) -> Any:
        record = self._steps.get(step)
        provenance = self._steps.get("_provenance", {}).get(step)
        if provenance is not None and step not in self._accounted_steps:
            self._accounted_steps.add(step)
            gateway.replay_models(provenance["models"])
            timing.replay_timings(provenance["spans"])
        return record

    def put(self, step: str, value: Any, provenance: dict, *, extend_provenance: bool = False) -> None:
        job = hold(self._db, self._job)
        steps = job.checkpoint or {}
        previous = steps.get("_provenance", {}).get(step) if extend_provenance else None
        if previous is not None:
            provenance = {key: previous[key] + provenance[key] for key in provenance}
        job.checkpoint = {
            **steps, step: value,
            "_provenance": {**steps.get("_provenance", {}), step: provenance},
            "_elapsed_seconds": self.prior_seconds + (time.perf_counter() - self._started_at),
        }
        self._steps = job.checkpoint
        self._db.commit()
        self._accounted_steps.add(step)

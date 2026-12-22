"""Which request, and which background job, a log line belongs to.

One question or upload passes through the API, a worker and the gateway, each with its own log. The id is
made where the request arrives, saved on the jobs it queues and sent along with every model call, so that
one search for it finds every line. Held in ContextVars: many requests and jobs run in one process at once."""

import contextlib
import contextvars
from concurrent.futures import Future, ThreadPoolExecutor

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
job_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("job_id", default=None)


def fields() -> dict[str, str]:
    """The ids that are known here, as log fields."""
    found = {"request_id": request_id.get(), "job_id": job_id.get()}
    return {name: value for name, value in found.items() if value}


@contextlib.contextmanager
def working_on(job):
    """Lines logged inside belong to `job` and to the request that queued it."""
    request, running = request_id.set(job.request_id), job_id.set(str(job.id))
    try:
        yield
    finally:
        job_id.reset(running)
        request_id.reset(request)


def submit(pool: ThreadPoolExecutor, fn, *args, **kwargs) -> Future:
    """pool.submit() with the caller's context, which a pool's own threads do not see: these ids, and also the
    chosen model, the experiment pin and the timing spans."""
    return pool.submit(contextvars.copy_context().run, fn, *args, **kwargs)

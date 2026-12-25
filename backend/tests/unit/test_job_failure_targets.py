"""Every job type says what runs it and what becomes failed along with its job."""

import uuid
from importlib import import_module
from types import SimpleNamespace

import pytest

from app.jobs.kinds import KINDS
from app.jobs.queue import mark_target_failed
from app.models import Job, JobType

# These make nothing that waits in a "working" state: a module is only saved once it is complete, and
# a judge run keeps its results on the job. Their pages read the job's own status.
WITHOUT_TARGET = {JobType.module_generation, JobType.study_judge}


@pytest.mark.parametrize("job_type", list(JobType))
def test_a_failed_job_fails_what_it_was_making(job_type):
    """A job type without fail_target raises nothing: the lecturer would only see a spinner that
    never ends. So a new type must name one in KINDS or be listed above."""
    target = SimpleNamespace(status="working", error=None)
    db = SimpleNamespace(get=lambda model, key: target)
    job = Job(
        job_type=job_type, document_id=uuid.uuid4(), last_error="boom", system_failure=False,
        payload={f"{item}_id": str(uuid.uuid4()) for item in ("flashcard_set", "review_set", "video")},
    )

    mark_target_failed(db, job)

    expected = "working" if job_type in WITHOUT_TARGET else "failed"
    assert target.status == expected, (
        f"{job_type.value}: give it a fail_target in KINDS, or list it in WITHOUT_TARGET if it makes nothing"
    )


@pytest.mark.parametrize("job_type", list(JobType))
def test_every_job_type_names_a_step_that_exists(job_type):
    """The step is a name, imported only when a job runs: a typing error would otherwise show up as a failed job."""
    module, function = KINDS[job_type].step.split(":")
    assert callable(getattr(import_module(module), function))

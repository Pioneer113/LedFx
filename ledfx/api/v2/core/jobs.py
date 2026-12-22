"""The jobs that v2 routes started: running, or finished lately."""

import asyncio
from collections.abc import Coroutine
from functools import partial
from typing import Annotated
from uuid import uuid4

from aiohttp import web

from ledfx.api.v2.core.binding import Depends
from ledfx.api.v2.core.problem import logged_problem
from ledfx.api.v2.models.jobs import Found, Job, JobKind
from ledfx.configuration.fields import JobId
from ledfx.errors import Conflict, NotFound

# How many finished jobs can still be read. The oldest is forgotten first.
FINISHED_JOBS_KEPT = 100


class Jobs:
    """Runs jobs and remembers them, in memory only. Loop only.

    The number of running jobs has no limit of its own: a route whose work is
    not worth doing twice at once hands out the job already running()."""

    def __init__(self) -> None:
        self._jobs: dict[JobId, Job] = {}  # the finished ones in finishing order
        self._tasks: dict[JobId, asyncio.Task[None]] = {}  # of the running ones
        self._targets: dict[JobId, str | None] = {}  # of the running ones
        self._cancelled: set[JobId] = set()  # of the running ones: they clean up

    def start(
        self,
        kind: JobKind,
        work: Coroutine[object, object, None],
        result: Found | None = None,
        target: str | None = None,
        can_cancel: bool = False,
    ) -> Job:
        """Run work as a job. result is the list that work appends to. target
        says what it works on, for a kind that can run on several at once.
        can_cancel: work, once cancelled, soon ends, and leaves nothing open or
        half done."""
        job = Job(
            JobId(str(uuid4())), kind, "running", can_cancel, result, problem=None
        )
        self._jobs[job.id] = job
        self._targets[job.id] = target
        self._tasks[job.id] = task = asyncio.create_task(work)
        task.add_done_callback(partial(self._finish, job))
        return job

    def running(self, kind: JobKind, target: str | None = None) -> Job | None:
        """The job of this kind that is running on target, if there is one. Not
        one that is being cancelled: it will find nothing more."""
        for job_id, its_target in self._targets.items():
            job = self._jobs[job_id]
            if job_id in self._cancelled:
                continue
            if job.kind == kind and its_target == target:
                return job
        return None

    def get_or_raise(self, job_id: JobId) -> Job:
        job = self._jobs.get(job_id)
        if job is None:
            raise NotFound("Job", job_id)
        return job

    async def cancel(self, job_id: JobId) -> Job:
        """Cancel a job, and wait until it has cleaned up. One that has finished
        stays as it is. Raises Conflict for a running one that can't be
        cancelled."""
        job = self.get_or_raise(job_id)
        task = self._tasks.get(job_id)
        if task is None:
            return job
        if not job.can_cancel:
            raise Conflict("This job can't be cancelled: it soon ends by itself")
        self._cancel_once(job_id)
        await asyncio.wait([task])
        return job

    async def cancel_all(self) -> None:
        """Cancel the running jobs, whatever they are, and wait until each has
        cleaned up."""
        tasks = list(self._tasks.values())
        for job_id in self._tasks:
            self._cancel_once(job_id)
        await asyncio.gather(*tasks, return_exceptions=True)

    def _cancel_once(self, job_id: JobId) -> None:
        """A second time would cut the clean-up short."""
        if job_id not in self._cancelled:
            self._cancelled.add(job_id)
            self._tasks[job_id].cancel()

    def _finish(self, job: Job, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            job.status = "cancelled"
        elif (error := task.exception()) is not None:
            job.status = "failed"
            job.problem = logged_problem(error, f"job {job.kind}")
        else:
            job.status = "succeeded"
        del self._tasks[job.id], self._targets[job.id]
        self._cancelled.discard(job.id)
        self._jobs[job.id] = self._jobs.pop(job.id)  # now the latest to finish
        finished = [j.id for j in self._jobs.values() if j.status != "running"]
        for job_id in finished[:-FINISHED_JOBS_KEPT]:
            del self._jobs[job_id]


JOBS_KEY: web.AppKey[Jobs] = web.AppKey("v2_jobs")


def _get_jobs(request: web.Request) -> Jobs:
    return request.app[JOBS_KEY]


JobsDep = Annotated[Jobs, Depends(_get_jobs)]


def add_jobs(app: web.Application) -> None:
    """Give app its jobs; they end when it shuts down."""
    jobs = Jobs()
    app[JOBS_KEY] = jobs

    async def cancel_jobs(app: web.Application) -> None:
        await jobs.cancel_all()

    app.on_shutdown.append(cancel_jobs)

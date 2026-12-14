"""One bounded queue across smoothing, paired L1s, other L1s and fixed effects."""
from __future__ import annotations

from collections import Counter, deque
import os
import sys
import time
import traceback

from common import (PIPES, WORK, encode, group, read, safe_child, write)
import jobs
import membership
import resources
import spatial


def worker(plan, job, attempt, retry, fds):
    """Linux workers share the read-only plan by copy-on-write, without a database."""
    try:
        with (attempt / "worker.log").open("x") as stream:
            for fd in (1, 2):
                os.dup2(stream.fileno(), fd)
            try:
                marker = jobs.execute(plan, job, attempt, retry, fds)
                result = {"status": "complete", "marker": marker["marker"]}
            except Exception as exc:
                traceback.print_exc()
                result = dict(status="review" if isinstance(exc, spatial.NeedsReview) else "failed",
                              error=type(exc).__name__)
            write(attempt / "result.json", result)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    except BaseException:
        traceback.print_exc()
        os._exit(1)


def sample(active):
    for pid, item in active.items():
        s = resources.sample(pid)
        item["rss"] = s["rss"]
        item["peak"] = max(item["peak"], s["rss"])
        item["processes"] = max(item["processes"], s["processes"])
        for name, n in s["threads"].items():
            item["threads"][name] = max(item["threads"].get(name, 0), n)


def identical(markers, fields):
    for key in fields:
        if len({r["result"][key] for r in markers}) > 1:
            raise ValueError("Inconsistent matched outputs: " + key)


class Queue:
    def __init__(self, plan, args, fds, budget, baseline=None):
        self.plan, self.args, self.fds, self.budget = plan, args, fds, budget
        if ("parent" in plan) != (baseline is not None):
            raise ValueError("P3 follow-up requires its parent receipt index")
        self.baseline = baseline
        self.unavailable_parent_l2 = []
        self.folder = WORK / plan["id"]
        self.started = time.monotonic()
        self.history = self.folder / "runs" / str(time.time_ns())
        self.history.mkdir(parents=True)
        self.active, self.status = {}, {}
        self.smooth, self.l1, self.l2 = {}, {}, {}
        self.ready = {key: deque() for key in ("smoothing", "primary", "other", "l2")}
        self.waiting, self.primary_waiting, self.busy = {}, {}, set()
        self.failures, self.reviews, self.seen = [], [], set()
        self.retries = set(args.retry)
        self.done = self.peak = self.peak_workers = self.worker_seconds = 0
        self.samples = []
        self.planned, self.partial = [], []
        self.pilot = False
        self.quarantined = set()

    def quarantine(self, marker):
        key = marker["key"]
        self.failures.append(key)
        self.status[key].update(status="failed", error="CrossPipelineMismatch")

    def has_target_l1(self):
        if self.baseline is None:
            return bool(self.l1)
        return any(p == PIPES[3] for _, p in self.l1)

    def enqueue(self, job):
        if self.baseline is not None and (job.stage not in ("l1", "l2") or job.pipeline != PIPES[3]):
            raise ValueError("Only P3 FEAT jobs may enter the follow-up queue")
        if job.key in self.seen:
            raise RuntimeError("Duplicate job")
        self.seen.add(job.key)
        job.checking = self.args.command == "check" or (
            self.args.command == "l2" and job.stage != "l2") or (
            self.args.command == "l1" and job.stage == "smoothing")
        which = job.stage
        if which == "l1":
            which = "primary" if job.pipeline in PIPES[:2] else "other"
        self.ready[which].append(job)

    def next_job(self, available):
        # Give spatial work a continuing share while prioritizing matched fits.
        counts = Counter(v["job"].stage for v in self.active.values())
        order = ["primary", "smoothing", "other", "l2"]
        if counts["smoothing"] * 4 < len(self.active) or not self.ready["primary"]:
            order.remove("smoothing")
            order.insert(0, "smoothing")
        if counts["l2"] * 4 <= len(self.active):
            order.remove("l2")
            order.insert(0, "l2")
        for q in order:
            queue = self.ready[q]
            if not queue or not available[queue[0].stage]:
                continue
            if q != "l2":
                return queue.popleft()
            for _ in range(len(queue)):
                job = queue.popleft()
                if self.busy.isdisjoint(p["output"] for p in job.parents):
                    return job
                queue.append(job)

    def start(self, job):
        attempt = safe_child(self.history, job.key)
        attempt.mkdir()
        retry = job.key in self.retries
        self.retries.discard(job.key)
        if job.stage == "l2":
            self.busy.update(p["output"] for p in job.parents)
        fresh = not job.marker.exists()
        earlier = self.folder / "attempts" / (job.key + ".json")
        if getattr(self.args, "resume_patient", False) and self.baseline is not None:
            if not fresh:
                # A sealed job already passed the numerical FEAT checks. Check its
                # exact dependency chain here and every product at handoff.
                from p3 import checked_marker
                marker = checked_marker(job, str(job.marker), self.plan)
                self.finish(job, marker, dict(status="complete", marker=marker["marker"], fresh=False))
                return
            prior_state = read(earlier)["status"] if earlier.is_file() else None
            if prior_state == "complete":
                raise ValueError("Completed P3 job lost its seal. Refusing to refit it.")
            if prior_state in ("running", "failed"):
                # Only after exclusive project and derivative locks. The job's own
                # lock and archive() guard against replacing marked or linked fits.
                retry = True
        if fresh and not job.checking and earlier.is_file() and not retry:
            prior = read(earlier)
            if prior["status"] in ("failed", "running", "review"):
                self.finish(job, None, dict(status=prior["status"] if prior["status"] == "review"
                                           else "failed", error="ExplicitRetryRequired",
                                           attempt=prior["attempt"]))
                return
        if fresh and not job.checking:
            write(earlier, dict(status="running", attempt=str(attempt)))
        sys.stdout.flush()
        sys.stderr.flush()
        pid = os.fork()
        if pid == 0:
            worker(self.plan, job, attempt, retry, self.fds)
        self.active[pid] = dict(job=job, attempt=attempt, fresh=fresh, start=time.monotonic(),
                                peak=0, rss=0, processes=0, threads={})
        self.peak_workers = max(self.peak_workers, len(self.active))

    def collect(self):
        for pid, item in list(self.active.items()):
            child, status = os.waitpid(pid, os.WNOHANG)
            if not child:
                continue
            del self.active[pid]
            job, attempt = item["job"], item["attempt"]
            data = (read(attempt / "result.json") if status == 0 else
                    dict(status="failed", error="WorkerExited", wait_status=status))
            elapsed = time.monotonic() - item["start"]
            data.update(attempt=str(attempt), elapsed=elapsed, peak_bytes=item["peak"],
                        threads=item["threads"], processes=item["processes"], fresh=item["fresh"])
            self.peak = max(self.peak, item["peak"])
            self.worker_seconds += elapsed
            marker = jobs.unseal(job.marker) if data["status"] == "complete" else None
            if not job.checking and item["fresh"]:
                write(self.folder / "attempts" / (job.key + ".json"), data)
                if marker and (job.stage != "smoothing" or marker["result"]["status"] != "reuse"):
                    self.budget.observe(job.stage, item["peak"])
            write(attempt / "metrics.json", data)
            self.finish(job, marker, data)

    def finish(self, job, marker, data):
        self.done += 1
        self.status[job.key] = dict(stage=job.stage, **data)
        if not marker:
            (self.reviews if data["status"] == "review" else self.failures).append(job.key)
        row = job.row
        if job.stage == "l2":
            self.busy.difference_update(p["output"] for p in job.parents)
            if marker and all((r, job.pipeline) in self.l1 for r in row["members"]):
                self.l2[row["membership"], job.pipeline] = marker
            return
        key = group(row)
        if job.stage == "smoothing":
            if marker:
                self.smooth[row["id"]] = marker
            if self.args.through == "smoothing":
                return
            if marker:
                for p in row["eligible"]:
                    self.enqueue(jobs.l1_job(self.plan, row, p, marker))
                return
            self.waiting[key] -= len(row["eligible"])
            self.primary_waiting[key] -= sum(p in PIPES[:2] for p in row["eligible"])
        else:
            if marker and row["id"] in self.quarantined:
                self.quarantine(marker)
            elif marker:
                self.l1[row["id"], job.pipeline] = marker
            self.waiting[key] -= 1
            self.primary_waiting[key] -= int(job.pipeline in PIPES[:2])
        if self.waiting[key] == 0:
            self.plan_l2(self.groups[key])
        elif self.primary_waiting[key] == 0 and self.args.through == "l2":
            self.plan_l2(self.groups[key], early=True)
            self.primary_waiting[key] = -1

    def plan_l2(self, rows, early=False):
        for row in rows:
            markers = [self.l1[row["id"], p] for p in row["eligible"] if (row["id"], p) in self.l1]
            try:
                identical(markers, ("mask_sha256", "mean_func_sha256", "task_design_sha256"))
            except ValueError:
                # A changed common input is not attributable to any one pipeline.
                # In a follow-up, isolate the addition from the validated parent.
                self.quarantined.add(row["id"])
                for p in row["eligible"]:
                    if self.baseline is not None and p != PIPES[3]:
                        continue
                    if (row["id"], p) in self.l1:
                        self.quarantine(self.l1.pop((row["id"], p)))
                for key, fitted in list(self.l2.items()):
                    if self.baseline is not None and key[1] != PIPES[3]:
                        continue
                    if any(m["marker"] in fitted["parents"] for m in markers):
                        self.quarantine(self.l2.pop(key))
        estimates, partial = membership.sets(rows, self.l1)
        if not early:
            self.partial.extend(partial)
        for est in estimates:
            if not early:
                self.planned.append(est)
            elif est["pipeline"] not in PIPES[:2]:
                continue
            if self.args.through == "l2" and est["analysis_level"] == "L2":
                if self.baseline is not None and est["pipeline"] != PIPES[3]:
                    if (est["membership"], est["pipeline"]) not in self.l2:
                        self.unavailable_parent_l2.append(est)
                    continue
                job = jobs.l2_job(self.plan, est, self.l1)
                if job.key not in self.seen:
                    self.enqueue(job)

    def telemetry(self, snapshot):
        elapsed = time.monotonic() - self.started
        message = dict(elapsed=round(elapsed, 1), pilot=self.pilot, completed=self.done,
                       failures=len(self.failures), review=len(self.reviews),
                       active=dict(Counter(v["job"].stage for v in self.active.values())),
                       ready={q: len(v) for q, v in self.ready.items()},
                       jobs_per_hour=round(3600 * self.done / max(1, elapsed)), **snapshot)
        if getattr(self.args, "resume_patient", False):
            # An observed queue ETA excludes cached receipts. Future dependent
            # memberships and the final verification pass cannot be timed yet.
            fresh = sum(v.get("fresh", False) and v["status"] == "complete" for v in self.status.values())
            pending = len(self.active) + sum(message["ready"].values())
            message.update(new_fits=fresh, eta_minutes=round(elapsed*pending/60/fresh, 1)
                           if fresh and self.active and not self.pilot else None)
        self.samples.append(snapshot["cpu_percent"] or 0)
        with (self.history / "resources.jsonl").open("a") as f:
            f.write(encode(message) + "\n")
        write(self.folder / "progress.json", message)
        print(encode(message), flush=True)

    def phase(self, groups, pilot, *, reconcile=False):
        self.pilot, self.groups = pilot, groups
        if reconcile:
            self.planned.clear()
            self.partial.clear()
            self.unavailable_parent_l2.clear()
        for k, rows in groups.items():
            if self.baseline is not None:
                self.baseline.seed(self, rows)
                if reconcile:
                    # Recompute intersections once. Seen keys protect existing P3
                    # fixed effects, including failed attempts, from resubmission.
                    self.plan_l2(rows)
                    continue
                targets = [r for r in rows if PIPES[3] in r["eligible"]]
                self.waiting[k], self.primary_waiting[k] = len(targets), -1
                for r in targets:
                    self.enqueue(jobs.l1_job(self.plan, r, PIPES[3], self.smooth[r["id"]]))
                if not targets:
                    self.plan_l2(rows)
                continue
            self.waiting[k] = sum(len(r["eligible"]) for r in rows)
            self.primary_waiting[k] = sum(p in PIPES[:2] for r in rows for p in r["eligible"])
            for row in rows:
                self.enqueue(jobs.smooth_job(self.plan, row))
        next_log = next_poll = next_sample = 0
        stalled = None
        try:
            while self.active or any(self.ready.values()):
                now = time.monotonic()
                if now >= next_sample:
                    sample(self.active)
                    next_sample = now + (0.75 if pilot else 2)
                self.collect()
                if now >= next_poll:
                    snapshot = self.budget.snapshot()
                    control = self.folder / "limit.json"
                    override = read(control)["cap"] if control.exists() else None
                    next_poll = now + 2
                if now >= next_log:
                    self.telemetry(snapshot)
                    next_log = now + 30
                while any(self.ready.values()):
                    running = [(v["job"].stage, v["rss"]) for v in self.active.values()]
                    slots = self.budget.capacity(snapshot, running, pilot, override)
                    job = self.next_job(slots)
                    if job is None:
                        break
                    self.start(job)
                if not self.active and any(self.ready.values()):
                    stalled = now if stalled is None else stalled
                    if now - stalled > 600 and not getattr(self.args, "resume_patient", False):
                        raise RuntimeError("No safe admission for ten minutes, inspect progress.json")
                else:
                    stalled = None
                if self.active or any(self.ready.values()):
                    time.sleep(0.25 if len(self.active) < 16 else 0.6)
        finally:
            # On an orchestration error never kill other users' jobs or release locks early.
            for pid in self.active:
                os.waitpid(pid, 0)
            self.telemetry(self.budget.snapshot())
            write(self.history / "status.json", self.status)
        for mid in {e["membership"] for e in self.planned}:
            keys = [(mid, p) for p in PIPES if (mid, p) in self.l2]
            try:
                identical([self.l2[k] for k in keys], ("mask_sha256",))
            except ValueError:
                for key in keys:
                    if self.baseline is not None and key[1] != PIPES[3]:
                        continue
                    self.quarantine(self.l2.pop(key))
        write(self.history / "status.json", self.status)

    def metrics(self):
        elapsed = time.monotonic() - self.started
        return dict(elapsed_seconds=int(elapsed), cpu_percent=round(sum(self.samples) / max(1, len(self.samples))),
                    peak_worker_mib=round(self.peak / 2**20), peak_workers=self.peak_workers,
                    worker_seconds=int(self.worker_seconds), jobs_per_hour=round(3600 * self.done / max(1, elapsed)),
                    failures=len(self.failures), review=len(self.reviews))

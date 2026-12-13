# Linux2 runbook

Run from an FSL-enabled Bash shell on Linux2 with read access to the lab
projects and private write access to this checkout and scratch. Keep all
terminal output and work directories on Linux2. No subject list or edits to
the task repositories are needed.

## 1. Start a new production run

Use this block when no job is running from this checkout. It handles both a
first clone and a clean fast-forward. The explicit lock during the update
guards against pulling code out from under a running coordinator.

```bash
(
  set -e
  umask 077
  cd /ZPOOL/data/projects
  repo=rf1-sra-denoising
  if [[ -d "$repo/.git" ]]; then
    cd "$repo"
    mkdir -p work
    flock -n work/project.lock git pull --ff-only origin main
  else
    git clone https://github.com/DVS-Lab/rf1-sra-denoising.git
    cd "$repo"
  fi
  bash code/launch.sh --jobs auto
)
```

The launcher sources `code/project_config.sh`, checks dependencies and
resources in the foreground, then starts a detached `nohup setsid -w`
process. It prints a PID and unique private log. A successful return from
the shell confirms submission only. The detached command runs preflight,
the representative pilot, the full queue and final checks in order. It
needs no confirmation between successful stages.

For subsequent commands use the checkout root.

```bash
cd /ZPOOL/data/projects/rf1-sra-denoising
source code/project_config.sh
```

### Queue P3 after an existing P0–P2 run

Paste this block in a Linux2 Bash shell from any directory. The original
checkout must already have sealed its plan. This selects that plan at
submission time, starts a detached process in a sibling checkout and prints
the private log. The `--overlap` option lets P3 start while P0–P2 finishes.
For an already queued older launch, use the switch procedure below.

```bash
(
  set -e
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  runner="${base}-p3"
  if [[ ! -d "$runner/.git" ]]; then
    git clone --branch main https://github.com/DVS-Lab/rf1-sra-denoising.git "$runner"
  fi
  cd "$runner"
  if ! grep -qs -- '--overlap' code/workflow.py; then
    mkdir -p work
    flock -n work/project.lock git pull --ff-only origin main
  fi
  plan=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan"])' "$base/work/current.json")
  bash code/launch_p3.sh "$base/work/$plan" --jobs auto --overlap
)
```

You can also supply the absolute plan directory printed by the original run.
The launcher uses the existing parent Python environment. The overlap
runner checks the original plan seal and the completion receipts for
the eligible spatial inputs. If smoothing is still underway, it waits for
remaining receipts. The P3 pilot checks the new fits against available
parent fits. P3 then runs its own L1 and fixed effects with the usual
resource limits. Omit `--overlap` on a first submission to wait for both
parent locks before preparation. Resume preserves the sealed plan's mode.

Once the independent fits finish, P3 takes both parent locks and checks
the final full-run report, the spatial seals and exact membership.
The join can add P3 fixed effects for newly identified matched subsets.
The run directory records the final report and manifest fingerprints in
`parent-handoff.json`. A terminal partial run contributes its successful
outputs. If the parent exits with just a pilot report, the P3 launch log
records the failure. The independent fits have their own completion
receipts and can be reused after the parent is repaired.

P3 uses the frozen acquisitions, approval decisions, task EVs, common
nuisance columns and validated spatial images. It audits the WM and CSF
components, records per-run eligibility and fits only P3 L1s and P3 fixed
effects. The pilot measures P3 resource use before the queue expands. The
automatic budget uses CPU, available RAM, scratch space and I/O pressure.
The parent checkout and derivative directories supply inputs throughout
the follow-up. The log reports P3 eligibility reasons. Zero qualifying P3
runs produce a partial result and an incomplete handoff flag.

The sibling's `work/current.json` and `latest-handoff.json` point to the
combined handoff. `all_four-L1.tsv` and `all_four-reward.tsv` require the
same runs across variants. If a multi-run subset would require a new
P0–P2 fixed-effects fit, `unavailable-parent-L2.tsv` records that subset
and the four-way reward table omits it. `summary.json` counts imported
parent fits separately from newly fitted P3 jobs. For progress use
`bash code/run_logged.sh status` in the sibling checkout.

Submitting the same plan again while queued reports the existing
submission. After a stop, submitting again validates completed P3 receipts
and runs pending jobs. For a reviewed, unmarked P3 failure, add the
appropriate `--retry JOB_ID` to the P3 launcher as in section 4.

### Switch a queued P3 launch to overlap

Run this once in the FSL-enabled Linux2 shell for a previously submitted
`--jobs auto` P3 launch. It reads the current original plan and fetches
the switch helper. The helper verifies the P3 checkout, invocation,
launch log, process ownership and kernel lock wait. It temporarily pauses
the identified waiter and rechecks that the original coordinator still
owns the parent lock. A confirmed idle waiter is terminated, the sibling
checkout is fast-forwarded under its own locks, and a detached overlap
launch takes its place. If P3 has progressed or its identity is uncertain,
the helper skips the switch.

Any FSL-enabled Linux2 terminal works, including a fresh shell in your
home directory. On x86-64 and ARM64 Linux, the helper can use Python's
standard library to [open a process descriptor](https://man7.org/linux/man-pages/man2/pidfd_open.2.html)
and [signal the verified waiter](https://man7.org/linux/man-pages/man2/pidfd_send_signal.2.html)
when the parent Python lacks those functions. If the kernel cannot open
the descriptor or pause the waiter, the original submission stays queued.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  runner="${base}-p3"
  source "$base/code/project_config.sh"
  plan=$("$DEN_PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan"])' "$base/work/current.json")
  git -C "$runner" fetch -q origin main
  revision=$(git -C "$runner" rev-parse FETCH_HEAD)
  git -C "$runner" show "$revision:docs/advance-p3.py" |
    "$DEN_PYTHON" - "$base/work/$plan" "$runner" "$revision"
)
```

### Check the P3 start and the original handoff

From any directory on Linux2, run this block to sample both detached
coordinators for 20 seconds. The fetch obtains the status script as a Git
object. Python reads the current logs, report timestamps and Linux process
counters. It prints aggregate activity and process names.

```bash
(
  set -eo pipefail
  repo=/ZPOOL/data/projects/rf1-sra-denoising
  source "$repo/code/project_config.sh"
  git -C "$repo" fetch -q origin main
  git -C "$repo" show FETCH_HEAD:docs/handoff-activity.py | "$DEN_PYTHON" -
)
```

The check identifies the live P3 command's `--overlap` option and
distinguishes a wait before P3 starts from a wait to combine results
after the independent fits finish. P3 can read spatial receipts and
audit inputs before its first worker snapshot. A final queue snapshot
can stay fixed during product verification, input checks and reporting.

An increasing audit or completion count or a new handoff file shows
progress. Each process tree has separate CPU, read and open file
measurements. They show activity between checkpoints. A quiet sample
leaves progress undetermined. FSL counts group processes by their
visible parentage at the end of the sample.

In the original P0–P2 launch, a `du` child of the coordinator after
the full queue drains means the product and input checks have returned.
It measures disk usage before the final tables and full record are
written. Wait for the completed handoff to call the run final.

If P3 exited after ten minutes without a safe worker slot, inspect the
reported pressure and worker failures separately. Once pressure subsides,
resubmit the original sealed plan in the same sibling checkout. For example,
to leave 20 GiB headroom and cap the queue at 16 workers including up to
four L2 workers, use

```bash
bash code/launch_p3.sh "$parent_plan" --overlap --jobs 16 --l2-jobs 4 --reserve-gib 20
```

Here `parent_plan` is the absolute directory of the original sealed plan.
Keep the original workflow revision. The worker count starts over during
validation. Completed fits with valid receipts are reused. A resource timeout
with no failed fits needs no job-specific `--retry`. The normal pressure
limits still apply and can pause or stop another invocation.

### Check matched coverage

From any Linux2 directory, run this once for the current aggregate
counts. This reads the original and sibling records without a pull,
workflow launch, image scan or upload.

```bash
(
  set -eo pipefail
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  git -C "$base" show FETCH_HEAD:docs/coverage.py | "$DEN_PYTHON" -B - "$base"
)
```

The primary comparison can be reported before P3 finishes. While the
original coordinator is verifying a drained, failure-free full queue,
the check can reconstruct **provisional** P0/P1 counts from its status
and inventory using the original membership rules. A pilot snapshot,
an unfinished queue or an inconsistent status file cannot supply those
counts. The provisional counts do not authorize downstream analyses.

For a completed or partial handoff, the report reconciles its saved
aggregate with the matched reward table. It counts each visit and
reward measure once for a complete set of identical constituent runs,
separating fixed effects from single-run L1 estimates. The four-way
report must point back to the current original plan. An empty or
pending report does not establish zero eligible cases.

### Compare P0 and P1 at group level

Run the [preliminary group comparison](p01-group.md) to estimate paired
reward changes in the bilateral nucleus accumbens, check coverage and
inspect whole-brain group means and differences for the three measures.
It uses the original fits and is independent of the P3 checkout.
The [age and P2 follow-up](p01-followup.md) tests whether the paired
accumbens change varies with age and displays three matched pipelines.

### Inspect matched P0/P1 maps privately

From a graphical Linux2 terminal with Tk in the parent Python, run
the following block to inspect one visit at a time. No P3 run is
required. The viewer reads existing products in memory. It saves no
images, changes no plan and opens no network service.

```bash
(
  set -eo pipefail
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  git -C "$base" show FETCH_HEAD:docs/pairs.py | "$DEN_PYTHON" -B - "$base"
)
```

Append `--check` after `"$base"` on the last command to check the first
pair without a display. The viewer uses the original frozen plan and
requires a drained full queue with no failures or reviews. While the
final report is pending, it reconstructs provisional membership from
completed jobs, independent of any pilot table. For a completed run,
it also reconciles membership and receipts with `p01-reward.tsv`.
It checks the selected pair's receipt chain, contrasts, product
fingerprints, common design, grids and masks before display.

Visit numbers are local to this snapshot. Visits with more available
measures appear first, with ties ordered by a hash of the visit key.
Choose a visit, a reward measure and COPE (contrast estimate), VARCOPE
(estimated variance) or ZSTAT (Z statistic). Both panels share a slice
and display limits. The scale clips at the 99th percentile of absolute
in-mask values for this pair and resets across visits, measures and map
types. Blue is negative and orange positive. There is no significance
threshold. Use these views for individual output checks only. Keep
screenshots and paths private.

### Optional read-ahead for the original Linux2 coordinators

During the original P0–P2 final checks or P3 input verification, use
this from any directory. It runs in the foreground. Interrupting the
helper leaves the two detached coordinators alone. Fetching the helper
does not update either working tree.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  plan=$("$DEN_PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["plan"])' "$base/work/current.json")
  git -C "$base" show FETCH_HEAD:docs/read-ahead.py |
    "$DEN_PYTHON" -u - "$base/work/$plan"
)
```

The helper checks live lock owners and the parent seal. It uses open
file paths and completion times as hints for small files the coordinators
may need soon. It can also read ahead on the shared input list if the
P3 input check is confirmed but the exact position is unknown. It skips
image contents. It never issues a completion receipt or edits an input,
fit or workflow file. Its own lock under `work/` prevents concurrent copies.

This is an optional attempt to reduce cold storage waits. File counts
measure speculative reads, not verification progress. A warm cache can
make it unnecessary, and extra reads can compete with other storage
users. Each path is considered once per invocation. There are up to 12
readers, dropping to two under moderate pressure. The helper stops
issuing batches after ten minutes, 3 GiB of small reads, high pressure
or a change of the monitored phase. In-flight reads may take longer.
It does not run alongside the full P3 worker queue.

## 2. Verify the environment or stop after preflight

The launcher honors the existing FSL environment. `FSLDIR` must identify the
installation supplying FEAT, FILM, FLAMEO, `feat_model`, `fsl_sub`, FSL
utilities and the identity matrix. Use the established local shell backend.
The doctor checks `fsl_sub --show_config`. An external queue would make the
local resource limits, inherited locks and completion checks unreliable.
Linux must provide `nohup`, `setsid`, `flock`, `du`, Bash and Git.

The defaults follow the upstream Linux2 and Shared Reward launchers.
The Python interpreter preference is an explicit `DEN_PYTHON`, then the
verified local `work/runtime`, then `.venv`, then the upstream audit interpreter if
installed, then `python3`. Only Python packages are used from the existing
environment. No ICA pipeline is invoked. Set `AFNI_BIN` to override the
Shared Reward AFNI directory. Preflight needs AFNI even when reuse seems
likely. An absent executable or invalid FSL setup stops launch.

### Missing Python dependencies

When a Python runtime module such as `psutil` is missing, `code/launch.sh`
creates a private `work/runtime` virtual environment using Python 3.10+
and `--system-site-packages`. It reuses the installed scientific libraries
and requests binary wheels for missing dependencies. The install needs
access to a package index or a wheel directory. To run offline, export
`PIP_NO_INDEX=1` and set `PIP_FIND_LINKS` to a directory of compatible wheels.
A lab mirror can be specified with `PIP_INDEX_URL`.

The helper validates imports before marking the environment ready. It leaves
the shared interpreter untouched and passes the chosen executable to both the
foreground doctor and the detached job. No activation or PATH change is needed.
A failed setup stops before detaching. Rerun the ordinary launch after fixing
the reported problem. Use `launch.sh run` only with an existing sealed plan.

The standalone doctor and preflight commands do not install packages.
To prepare Python before these commands, use

```bash
source code/project_config.sh
DEN_PYTHON="$("$DEN_PYTHON" code/prepare_runtime.py)"
export DEN_PYTHON
```

For a fully independent environment, including test dependencies, use

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export DEN_PYTHON="$PWD/.venv/bin/python"
```

For an inspection-only pass, use the next two commands **instead of** the
production launch. The dry run creates only private preparation files,
metadata caches and design previews. It does not fit a GLM or blur a scan.
The initial source/output SHA-256 checks can take time.

```bash
bash code/run_logged.sh doctor
bash code/run_logged.sh preflight --jobs auto
```

The CLI prints the plan directory. Review its `inventory.tsv`,
`preparation-issues.json`, `confound-audit.json`, `estimate.json` and
`preview/`. For missing smoothing, design previews use a reserved input
name only for `feat_model`. The real FSF is rendered with a verified image
after smoothing. Never submit a preview FSF.

When ready, `bash code/launch.sh run --jobs auto` uses that frozen plan.
The regular launch performs these same gates automatically. Do not launch
a second worker pool while a process is active.

### Read-only inputs and private locations

| Variable | Default |
|---|---|
| `RF1_SRA_UPSTREAM_ROOT` | `/ZPOOL/data/projects/rf1-sra-linux2` |
| `BIDS_ROOT`, `FMRIPREP_ROOT` | `bids` and `derivatives/fmriprep` under upstream |
| `SOCDOORS_ROOT` | `/ZPOOL/data/projects/rf1-sra-socdoors` |
| `SHAREDREWARD_ROOT` | `/ZPOOL/data/projects/rf1-sra-sharedreward` |
| `TRUST_ROOT` | `/ZPOOL/data/projects/rf1-sra-trust` |
| `SOURCE_EXCLUSIONS_ROOT` | `/ZPOOL/data/sourcedata/sourcedata/rf1-sra-exclusions` |
| `TOOLS_ROOT` | `/ZPOOL/data/tools` |
| `SCRATCH_ROOT` | `/ZPOOL/data/scratch` |
| `DEN_OUTPUT_ROOT` | `derivatives` inside this checkout |

Set overrides before sourcing configuration or launching. Use absolute
paths without spaces. Keep source roots separate from the checkout's work
area, scratch subdirectory and derivative root. If additional binding
decisions live outside the canonical QC files, set `RF1_RUN_DISPOSITIONS`.
For independently verified visit-specific ages use `RF1_VISIT_AGES`.
See [the inventory contract](inventory.md) for exact keys and columns.
A changed governance contract should be reconciled with the upstream
project. Never bypass it by emptying tables or making a new list of IDs.

## 3. Monitor and tune

### One status check from any directory

Paste this block into a Linux2 shell, including a new shell in your home
directory. It uses Python's standard library and reads the existing RF1
records. The timestamp identifies the last worker observation even after
the coordinator has exited.

```bash
python3 - <<'PY'
import json
import os
from datetime import datetime
from pathlib import Path

work = Path("/ZPOOL/data/projects/rf1-sra-denoising/work")

def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}

def stamp(path):
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")

lock = work / "project.lock"
if lock.is_file():
    st = lock.stat()
    key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    try:
        holder = "none visible"
        for line in Path("/proc/locks").read_text().splitlines():
            fields = line.split()
            if len(fields) >= 6 and fields[1:4] == ["FLOCK", "ADVISORY", "WRITE"] and fields[5] == key:
                holder = fields[4]
                break
        print("RF1 project lock holder", holder)
    except OSError:
        print("Kernel lock information unavailable")

current = read(work / "current.json")
if not current:
    log = max(work.glob("*.log"), key=lambda p: p.stat().st_mtime_ns, default=None)
    print("No sealed plan. Last detached log update", stamp(log) if log else "unavailable")
    if log:
        last = "none recorded"
        with log.open(errors="replace") as stream:
            for line in stream:
                if line.startswith(("Preparing ", "Audited ", "Traceback ")):
                    last = line.split(" under ", 1)[0].strip()
        print("Last inventory or error message", last)
else:
    plan = work / current["plan"]
    latest = read(plan / "latest.json")
    print("Last stage result", latest.get("stage"), latest.get("result"))
    counts = latest.get("counts", {})
    if any(k.startswith("planned_") for k in counts):
        print("Planned L1 fits", {v: sum(n for k, n in counts.items()
              if k.startswith("planned_") and k.endswith("_" + v)) for v in ("P0", "P1", "P2", "P3")})
    path = plan / "progress.json"
    q = read(path)
    if q:
        print("Worker sample", stamp(path), "pilot" if q["pilot"] else "full queue")
        print("Active", q["active"], "ready", q["ready"])
        print("Finished jobs", q["completed"], "failures", q["failures"], "review", q["review"])
        print("CPU %", q["cpu_percent"], "I/O stall %", q["io_stall_percent"])
    report = max(plan.glob("runs/*/summary.json"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if report:
        issues = read(report).get("variant_issues", {})
        print("P3 eligibility issues", {k: n for k, n in issues.items() if k.startswith("P3-")})
failure = work / "failures/latest.json"
if failure.is_file():
    data = read(failure)
    print("Last recorded failure", stamp(failure), data.get("stage"), data.get("counts"))
PY
```

### Detailed telemetry

When the host looks idle, check the log printed by the RF1 launcher. The
following commands use the most recently modified RF1 launch log from this
checkout. If you have the path printed at launch, use it for `log`.

```bash
bash code/run_logged.sh status
log=$(ls -t work/*.log | head -1)
grep -E '^(Resources |Preparing |Audited |Using verified frozen plan |Frozen plan |\{"active":|\{"counts":|Traceback )' "$log" | tail -4
```

| Most recent entry in this launch | What it tells you |
|---|---|
| `Resources` | The detached process finished its dependency check. Its initial directory scan and input fingerprints run serially. The next progress message can take time. |
| `Preparing` or `Audited` | Up to eight threads audit the inputs. The log reports every hundred runs in input order. |
| `"pilot":true` in a resource sample | The pilot admits at most eight workers while measuring representative jobs. Full processing follows a successful pilot and its storage and provenance checks. |
| `"pilot":false` in a resource sample | Compare `active`, `ready` and `completed` across consecutive samples. With a persistent backlog, inspect the live cap in `status`, usable CPUs, available RAM, per-stage RSS budgets, scratch headroom, swap traffic and I/O pressure. |
| A result record or `Traceback` | Check its stage and result or inspect the exception locally. A previous invocation's failure can still appear in `status` during a new preflight. |

During a quiet preflight, run `python3 docs/preflight-activity.py` from this
checkout. It finds the RF1 coordinator holding the project lock, reads its
own launch log and samples its CPU time and Linux read counters for five
seconds. It also counts successful spatial hash checks cached in this
checkout across launches. A single run can verify several files. The first
audit count appears after the first hundred runs return in inventory order.

For a launch running older code, the same report works directly from a
fetched Git object while the checkout stays at its launched revision.

```bash
git fetch origin main && git show FETCH_HEAD:docs/preflight-activity.py | python3 -
```

Large reads can come from checking the source BOLD, mask and smoothed BOLD
against their SHA-256 receipts. A preflight coordinator waiting on its
threads can accumulate reads while its main thread shows a futex wait.
The host I/O pressure printed at launch is one observation. The fitting
queue samples pressure again when deciding whether to start each group of
workers.

An `auto` launch already expands after the pilot. A numeric live cap can
release slots previously held by a lower cap, up to the launch ceiling.
Host-wide `top` includes other projects. Swap traffic over the sampling
interval is the measurement that affects admission.

After preflight, locate the frozen plan and follow resource telemetry.

```bash
source code/project_config.sh
plan="work/$("$DEN_PYTHON" -c 'import json; print(json.load(open("work/current.json"))["plan"])')"
cat "$plan/estimate.json"
tail -f "$(ls -t "$plan"/runs/*/resources.jsonl | head -1)"
```

Stop `tail` with Ctrl-C. The detached coordinator continues. It samples the
process tree, resource pressure and disk space, logging approximately every
30 seconds. The pilot covers observed tasks, visits, scanner eras, spatial
sources, optional EVs, pipelines and complete or partial input sets. Whole
participant-session measure groups stay together in the pilot. Its size
depends on available combinations. A maximum of eight workers share the
pilot budget. Inspect per-job `metrics.json` for tool thread counts and
tree RSS. Check `pilot-storage.json` for pilot disk use and projected
remaining bytes. The pilot stops escalation after a failed job, invalid
design, changed input, mismatched output or inadequate space. An input
already above 6.6 mm is held for review. A technically valid smoothed
output outside the classic tolerance band is retained and flagged.

For the full queue `--jobs auto` targets 90% of usable CPUs subject to
RAM, scratch, other work and I/O pressure. The default reserves are two
CPUs and 12 GiB. To choose ceilings at launch, for example, use
`bash code/launch.sh --jobs 48 --smooth-jobs 8 --l2-jobs 8 --reserve-cpu 4 --reserve-gib 20`.
These are example settings. Check the actual machine first. All stages
share one budget. See [resource details](resources.md).

To reduce concurrency during a run, then later remove the live cap, use

```bash
bash code/run_logged.sh limit --jobs 24
# Later, when headroom returns
bash code/run_logged.sh limit --jobs auto
```

The cap persists for this plan, including on resume. It cannot raise the
original ceiling. Reductions drain existing jobs without terminating them.
Ten minutes without any running worker or safe admission stops the run
for investigation. Resume after addressing the resource problem.

## 4. Check and recover

A validated receipt binds each job to its inputs, parent markers, output
paths and product fingerprints. The checker reads actual designs and
images again. Valid existing work is skipped for fitting. A directory
alone never qualifies. Output-specific locks and project locks prevent
duplicate writers. Never remove a lock file to get around a running job.

After processing stops, these commands verify existing outputs without
fitting anything. Each command checks its prerequisites. Only the last
is needed for a complete independent audit.

```bash
bash code/run_logged.sh check --stage smoothing
bash code/run_logged.sh check --stage l1
bash code/run_logged.sh check --stage l2
```

Use the resume command with the original code, environment and plan.

```bash
bash code/launch.sh run --jobs auto
```

Missing, unstarted jobs proceed. A failed or interrupted unmarked attempt
requires explicit recovery. Inspect the latest private `problems.json`,
the named attempt's `worker.log`, `feat.log` or AFNI logs and any partial
outputs. Interrupted jobs may have only a `running` entry under
`$plan/attempts/`. Confirm earlier child processes are finished. For a
specific failed ID, copied from the **private** report, use

```bash
read -r -p "Job key from problems.json: " job
bash code/launch.sh run --jobs auto --retry "$job"
```

Repeat the `--retry` option for multiple reviewed IDs. Only named unmarked
partials can be moved into their sibling `archives/` directory. This
resumes the frozen queue, including any pending jobs and eligible downstream
fits. Other failed jobs are preserved. A changed **marked** success or
cross-pipeline mismatch requires investigation. A retry does not replace a
validated output. Missing or changed inputs, designs or tool versions
require a new preflight. Fix upstream issues through the authoritative
source process. Do not rewrite inputs from this checkout.

Use the ordinary launch for a new plan. Effective input changes, workflow
code, tools, configuration or template changes select a different plan
directory. Log-only Git commits do not invalidate fitted results. Large
image metadata signatures include size, inode, device, mtime and ctime.
Small files use SHA-256. See [smoothing evidence](smoothing-specification.md)
for the stronger source checks and their private cache. Keep the checkout,
work trees, scratch and derivatives until the provenance and recovery
requirements have been reviewed.

## 5. Read the handoff

`status` shows the latest report directory. The authoritative pointer for
the last completed reporting pass is `$plan/latest-handoff.json`. Check its
`complete` flag, the current launch's exit and `problems.json`. A prior
handoff can remain while a new run is in progress or a pilot has stopped.
A nonzero exit can accompany useful verified partial results. An ineligible
variant or missing task stays visible in the inventory.

| Private file in a run directory | Meaning |
|---|---|
| `run-status.tsv`, `status.json` | Every discovered key and each attempted job, including unstarted and failed states |
| `smoothing.tsv` | Spatial receipts, QC, measured inputs and outputs |
| `L1.tsv`, `L2.tsv` | Technical fits, provenance and design paths. All other L1 contrasts remain in the FEAT directory and product ledger |
| `L2-plan.tsv`, `partial-doors.tsv` | Unique membership plans and missing Doors constituents |
| `reward.tsv` | One row per validated pipeline and explicit input set, including labeled passthroughs |
| `p01-reward.tsv`, `all_four-reward.tsv` | Complete matched participant-session reward sets for each comparison |
| `p01-L1.tsv`, `all_four-L1.tsv` | All matched run-level L1s, including runs without a complete reward pair |
| `summary.json`, `problems.json` | Technical counts, fit rank/DOF, scoped availability, storage, resource and failure summaries |

TSVs use empty fields or JSON nulls for unavailable values. Arrays encode
ordered constituents. `members` links to `id` in `L1.tsv` within pipeline.
`scopes` lists `variant`, `p01` and/or `all_four`. A pipeline may contribute
different estimates for different available sets. A single run can be a
matched passthrough even when two usable runs remain in another scope.
The combined Doors measure always requires both tasks. Use a matched table
for paired work, and retain the exact constituent vectors and scaling.

## 6. Publish safe aggregate records

Publication is a separate, deliberate action. Run after preflight, pilot
or completion. A failed dependency or preparation check can also create a
restricted failure record. Do not send private logs.

```bash
bash code/run_logged.sh publish
```

The publisher validates the current plan's records and any pending launch
failure summaries. Its schema accepts only known count and metric keys,
a source commit, a stage and a result. It verifies the source revision
is in the history of remote main. It creates a separate temporary Git
index and appends only content-addressed records under `logs/records/`
to the fetched remote tip. Identical records are skipped. A concurrent
remote update can reject the push. Repeat the same command without forcing.

Publication leaves local HEAD, staged changes and the active checkout
unchanged. After workers stop, the next fast-forward brings in those
records. Never stage raw logs or manifests. Use specific source paths and
`make privacy` for development commits.

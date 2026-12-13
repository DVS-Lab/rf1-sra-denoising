# Linux2 resource controls

One coordinator admits smoothing, L1 and fixed-effects workers. Each worker
occupies a slot. The launcher sets AFNI, OpenMP and numerical-library thread
counts and local FSL submission parallelism to one. Preflight checks for a local
`fsl_sub` shell backend. Check the observed tool thread counts during the pilot.
A threaded library may have idle helper threads even when computation is serial.

## Reading the measurements

Private `progress.json` and each launch's `resources.jsonl` report queue lengths,
throughput, cumulative completion and failure counts, and the following gauges.

| Gauge | Meaning |
|---|---|
| `logical_cpus`, `physical_cores` | Host topology reported by psutil |
| `affinity_cpus`, `cpuset_cpus`, `cgroup_quota`, `usable_cpus` | Allowed logical CPU count, intersection with cpusets, CPU-time quota in cores, and resulting integer capacity before reserves |
| `cpu_percent`, `iowait_percent` | Interval deltas on allowed CPUs, including other processes |
| `other_imaging` | Counts by recognized process name outside the coordinator tree, best effort without command lines |
| `host_ram`, `host_available`, `total_bytes`, `available_bytes` | Host memory and the current effective allocation, in bytes |
| `swap_used`, `swap_bytes_per_second` | Occupancy and recent total swap in plus out |
| `disk`, `busiest_disk_percent` | Space on scratch and derivative filesystems and highest observed device busy fraction in percent |
| `memory_stall_percent`, `io_stall_percent` | Linux full-stall pressure averages over ten seconds |
| `peak_tree_bytes`, `rss_budget` | Largest observed completed fresh job RSS per stage and per-worker memory allowances |

Linux uses visible cgroup v2 and conventional v1 mounts under `/sys/fs/cgroup`,
including ancestor limits. A fractional CPU quota rounds down with one worker
possible for a sub-core quota. The tighter of the memory limit and high watermark
applies. Inactive file cache is treated as reclaimable. Unavailable optional
counters appear as null. Device counters also see unrelated work and may not
describe a network or ZFS mount individually.

The coordinator samples each worker and descendants through all Linux task
child lists or psutil's recursive API. Each private attempt's `metrics.json`
retains maximum summed resident bytes, maximum process count and maximum
observed thread counts by tool. Sampled peaks may miss short processes and
double-count shared pages. Zero observed RSS for an unsampled quick check
provides no evidence that a real fit uses zero memory.

## Admission policy

* Pilot runs use at most eight simultaneous workers. For full execution,
  `--jobs auto` targets 90% of CPU capacity remaining after the reserve,
  rounded up. A numeric job limit replaces the automatic target within that
  remaining capacity. Available idle CPUs, independent smoothing and L2
  limits and the live cap can reduce admissions. A lower limit lets active
  jobs finish. It never kills existing processes.
* During P3 overlap, recent parent telemetry reserves slots for the
  remaining original workers and their estimated peak memory. The
  sibling reads the parent's atomic snapshot during each budget poll.
  A drained queue releases those reservations immediately. Snapshots
  older than 90 seconds expire. Both coordinators observe the shared
  machine's live memory, swap and I/O pressure.
* Directory discovery, participant metadata, source fingerprints,
  smoothing evidence, prepared inputs and product checks use up to
  eight readers within the launch limits. Source, prepared-input and
  product passes report counts every 250 entries and at completion.
* Initial memory estimates in GiB are 3 for smoothing, 3 for L1 and 2 for L2.
  The high-water estimate uses 125% of sampled peak RSS, with floors of 3,
  1.5 and 1 GiB respectively. Keep the AFNI allowance even for very fast
  upstream checks. Subtract the RAM reserve and each running job's remaining
  expected growth from available memory. Account for new workers immediately,
  including those still waiting for a first sample.
* Halve the CPU ceiling during swap activity, I/O wait ≥10%, full I/O pressure
  ≥5%, full memory pressure ≥1% or a device busy ≥95%. Defer new starts for
  swap traffic ≥1 MiB/s, I/O wait ≥25%, full I/O pressure ≥15%, full memory
  pressure ≥5% or less than 1 GiB free in either location. This last safeguard
  complements the preflight estimate for the entire cohort. After preflight,
  reserve the largest estimated scratch footprint (five uncompressed float
  BOLD series) per active or starting worker, plus 1 GiB of free space.
  Slots become available again as scratch pressure eases.
* Treat throughput and CPU utilization as observed results. Check the pilot
  and full logs on Linux2 before interpreting available capacity. The live cap
  can be lowered and later raised up to the launch ceiling without refitting
  completed jobs. See the [Linux2 runbook](linux2-runbook.md).

## Reusing checks

Each verification pass still scans for new or missing runs, checks
eligibility and reads the current file metadata. A P3 resume shares one
source and smoothing inventory between the two plans in that pass.
Later phases start a new scan.

For small files, the coordinator remembers SHA-256 results in memory
and checks path, device, inode, byte count, modification time and change
time before reuse. Forked workers inherit this bounded cache. New fitted
product receipts also bind stable file versions to their path and SHA-256
under the receipt seal. This lets a later process check the seal and file
version without reopening an unchanged design. A missing version hint or
a changed file version requires a digest check. Recently changed files
and files with whole-second change times bypass reuse. An absent file
or a different digest fails verification. The NIfTI fingerprint and
spatial lineage checks are unchanged.

These changes apply to new plans. Keep both existing production
checkouts at their launch revisions when continuing a frozen plan.

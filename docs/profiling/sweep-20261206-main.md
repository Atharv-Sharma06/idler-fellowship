# Concurrency sweep `sweep-20261206-main`

Written 2026-12-07 22:44:18 UTC.

## Setup

| Item | Value |
| --- | --- |
| Agent | `oracle` (expected reward 1.0) |
| Tasks | pf-cpu, pf-io, pf-mem |
| Levels | 1, 2, 4, 6, 8, 12 |
| Trials per level | 24 (8 samples x 3 tasks) |
| Repeats | 3 (order: alternating) |
| Sampling | host every 1 s, docker stats every 5 s, docker info every 30 s, GPU every 10 s |
| Results | `/home/atharv/projects/CascadeBench/.scratch/prof/sweeps/sweep-20261206-main` |
| Harbor backend | api |
| vm_memory_gib | 31.07 |
| vm_memory_available_gib | 29.74 |
| vm_cpus | 24 |
| swap_used_mib | 197.9 |
| load_average | 0.00 0.00 0.00 |
| harbor_version | 0.28.0 |
| containers_running_at_start | 0 |
| docker_server_version | 29.9.2 |
| harbor_api_backend | cascadebench.harbor |
| settings_concurrency_trials | 4 |

## Recommendation

**Recommended concurrency from this sweep: 12** (rule `raised`).

- Best eligible level: 12 at 23.82 trials/min.
- Levels within 10% of it: [12]; smallest: 12.
- Level 12's throughput interval [23.57, 24.07] lies above the baseline's [10.49, 10.80]; raising to 12.

Criteria: throughput within 10% of the best eligible level; at most 0 infrastructure errors, 0 timeouts and 0 wrong rewards per level; peak memory at most 23.07 GiB (VM 31.07 GiB minus 8.00 GiB headroom); swap growth at most 64 MiB; baseline 4; a raise needs non-overlapping 95% intervals.

Declared limits of the real benchmark (independent of this sweep): 2.0 CPUs and 4096 MiB per trial allow at most 5 concurrent trials by memory and 12 by CPU. Use the smallest of the sweep's recommendation, this bound and, for paid runs, the rate-limit bound (`python -m cascadebench.profiling rate-limit ...`).

## Per level

Throughput counts trials that finished without an exception and with the expected reward, per minute of job wall time (Harbor start to exit). CPU is the whole VM (100% = all CPUs busy). Memory is VM memory in use (total minus available).

| Level | Repeats | Throughput, trials/min (mean [95% CI]) | Speed-up vs 1 | Wall s (mean) | Correct / planned | Infra errors | Timeouts | Wrong rewards | Agent errors | CPU % p95 / max | Peak mem used GiB | Mem increase GiB | Swap growth MiB | Peak containers |
| ---: | ---: | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 1 | 3 | 2.97 [2.88, 3.05] | 1.00 | 485.3 | 72 / 72 | 0 | 0 | 0 | 0 | 6.8 / 8.7 | 2.49 | 1.07 | 0.0 | 1 |
| 2 | 3 | 5.67 [5.63, 5.71] | 1.91 | 254.0 | 72 / 72 | 0 | 0 | 0 | 0 | 11.4 / 12.9 | 2.51 | 1.09 | 0.0 | 2 |
| 4 | 3 | 10.64 [10.49, 10.80] | 3.59 | 135.3 | 72 / 72 | 0 | 0 | 0 | 0 | 19.4 / 21.7 | 3.55 | 2.10 | 0.0 | 4 |
| 6 | 3 | 14.65 [14.06, 15.25] | 4.94 | 98.3 | 72 / 72 | 0 | 0 | 0 | 0 | 27.0 / 30.3 | 3.63 | 2.18 | 0.0 | 6 |
| 8 | 3 | 18.05 [17.62, 18.48] | 6.08 | 79.8 | 72 / 72 | 0 | 0 | 0 | 0 | 34.5 / 37.6 | 4.67 | 3.22 | 0.0 | 8 |
| 12 | 3 | 23.82 [23.57, 24.07] | 8.03 | 60.4 | 72 / 72 | 0 | 0 | 0 | 0 | 51.2 / 53.4 | 5.77 | 4.31 | 0.0 | 12 |

## Per-trial phase timings (seconds, mean / p95 over all trials of the level)

`overhead` is trial time outside the four phases (log copies and the `docker compose down` teardown).

| Level | Environment setup | Agent setup | Agent execution | Verifier | Overhead | Total |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | 2.0 / 2.2 | 0.0 / 0.0 | 7.8 / 11.1 | 6.3 / 6.6 | 4.0 / 4.1 | 20.2 / 23.6 |
| 2 | 2.0 / 2.3 | 0.0 / 0.0 | 7.9 / 11.2 | 6.4 / 6.6 | 4.1 / 4.3 | 20.4 / 23.8 |
| 4 | 2.2 / 2.5 | 0.0 / 0.0 | 8.0 / 11.4 | 6.6 / 7.0 | 4.2 / 4.6 | 21.0 / 24.8 |
| 6 | 2.5 / 3.1 | 0.0 / 0.0 | 8.2 / 11.9 | 7.0 / 7.9 | 4.5 / 5.3 | 22.2 / 26.3 |
| 8 | 2.8 / 3.5 | 0.0 / 0.0 | 8.4 / 12.3 | 7.5 / 8.6 | 4.7 / 6.0 | 23.4 / 29.0 |
| 12 | 3.6 / 4.7 | 0.0 / 0.0 | 8.9 / 13.2 | 8.2 / 10.0 | 5.4 / 7.3 | 26.1 / 32.9 |

## Other resources (worst repeat)

| Level | Load1 max | Busiest core max % | Disk write p95 MB/s | Disk read p95 MB/s | Docker CPU peak % | Docker mem peak MiB | Harbor process tree RSS peak MiB | Processes peak | GPU util max % | Leftover projects |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1.74 | 100.0 | 9.4 | 0.7 | 100.4 | 1029.1 | 533.0 | 22 | 23 | 0 |
| 2 | 4.34 | 100.0 | 403.5 | 301.5 | 199.9 | 1030.7 | 492.1 | 22 | 9 | 0 |
| 4 | 4.91 | 100.0 | 620.8 | 584.2 | 320.3 | 2058.4 | 602.1 | 16 | 9 | 0 |
| 6 | 5.26 | 100.0 | 618.0 | 749.0 | 599.4 | 2086.3 | 817.4 | 22 | 8 | 0 |
| 8 | 8.52 | 100.0 | 622.9 | 793.3 | 802.0 | 3098.4 | 1027.2 | 28 | 8 | 0 |
| 12 | 9.96 | 100.0 | 832.6 | 791.1 | 967.5 | 4121.1 | 1261.7 | 35 | 8 | 0 |

## Gates

| Level | Eligible | Within tolerance of best | Reasons |
| ---: | --- | --- | --- |
| 1 | yes | no | - |
| 2 | yes | no | - |
| 4 | yes | no | - |
| 6 | yes | no | - |
| 8 | yes | no | - |
| 12 | yes | yes | - |

## Runs

| Job | Level | Round | Wall s | Correct / planned | Trials/min | Exit | Interrupted | Exceptions | Error |
| --- | ---: | ---: | ---: | --- | ---: | ---: | --- | --- | --- |
| `pf-sweep-sweep-20261206-main-c01-r1` | 1 | 1 | 481.2 | 24 / 24 | 2.99 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c02-r1` | 2 | 1 | 253.2 | 24 / 24 | 5.69 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c04-r1` | 4 | 1 | 134.6 | 24 / 24 | 10.70 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c06-r1` | 6 | 1 | 97.6 | 24 / 24 | 14.75 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c08-r1` | 8 | 1 | 80.6 | 24 / 24 | 17.87 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c12-r1` | 12 | 1 | 60.6 | 24 / 24 | 23.76 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c12-r2` | 12 | 2 | 60.6 | 24 / 24 | 23.77 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c08-r2` | 8 | 2 | 79.1 | 24 / 24 | 18.21 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c06-r2` | 6 | 2 | 97.1 | 24 / 24 | 14.83 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c04-r2` | 4 | 2 | 135.1 | 24 / 24 | 10.66 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c02-r2` | 2 | 2 | 254.2 | 24 / 24 | 5.67 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c01-r2` | 1 | 2 | 491.8 | 24 / 24 | 2.93 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c01-r3-a2` | 1 | 3 | 482.8 | 24 / 24 | 2.98 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c02-r3` | 2 | 3 | 254.7 | 24 / 24 | 5.65 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c04-r3` | 4 | 3 | 136.2 | 24 / 24 | 10.58 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c06-r3` | 6 | 3 | 100.1 | 24 / 24 | 14.38 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c08-r3` | 8 | 3 | 79.6 | 24 / 24 | 18.08 | 0 | - | - | - |
| `pf-sweep-sweep-20261206-main-c12-r3` | 12 | 3 | 60.2 | 24 / 24 | 23.94 | 0 | - | - | - |

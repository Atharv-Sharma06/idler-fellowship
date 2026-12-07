# Profiling tasks

Synthetic load tasks for the concurrency sweep (`docs/PROFILING.md`). They are
not benchmark tasks. Everything in this directory is generated:

```bash
python -m cascadebench.profiling.taskgen --out tasks/profiling          # regenerate
python -m cascadebench.profiling.taskgen --out tasks/profiling --check  # verify
```

| Task | Load |
| --- | --- |
| `pf-cpu` | about 10 s of single-threaded integer work (360000000 steps) |
| `pf-mem` | 1024 MiB allocated, touched and held for 5 s |
| `pf-io` | 1024 MiB written in 8 files with fsync, read back, deleted |

Fixed parameters:

| Parameter | Value |
| --- | --- |
| `version` | `1.0.0` |
| `cpus` | `1` |
| `base_memory_mb` | `512` |
| `cpu_seconds` | `10.0` |
| `cpu_iterations_per_second` | `36000000` |
| `lcg_a` | `48271` |
| `lcg_c` | `12345` |
| `lcg_m` | `67108859` |
| `lcg_seed` | `20261205` |
| `mem_mb` | `1024` |
| `mem_hold_s` | `5` |
| `mem_limit_headroom_mb` | `512` |
| `io_mb` | `1024` |
| `io_files` | `8` |
| `io_pattern` | `cascadebench-profiling-io` |
| `verifier_timeout_s` | `120.0` |
| `build_timeout_s` | `600.0` |
| `io_agent_timeout_s` | `300.0` |

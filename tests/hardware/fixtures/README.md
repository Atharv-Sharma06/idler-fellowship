# Fixtures for the hardware diagnostics tests

`captured/` holds real output of the commands `cascadebench.hardware` runs,
recorded on the development workstation (Windows 11 host, Ubuntu 26.04 on WSL 2,
Docker Desktop, RTX 5090) on 2026-12-05. Files are byte-for-byte what the command
printed, except that three identifiers were replaced with neutral values: the
Windows account name in paths (`user`), the WSL distribution GUID and the Docker
daemon ID (all zeros). The `*.utf16le.bin` files are the raw UTF-16 output of
`wsl.exe`, kept binary on purpose.

A few captured files come from commands the diagnostics do not run in exactly
that form. They exercise the parsers on real output of a different shape:

- `df_byte_blocks.txt`: `df -PT -B1` in the `docker-desktop` distribution
  (the diagnostics ask for 1024-byte blocks).
- `df_device_with_spaces.txt`: `df -PTk -- /Docker/host`, whose device name
  contains spaces.
- `df_missing_path.stderr.txt`: stderr of `df` for a path that does not exist.
- `docker_*_daemon_down.*`: `docker info` and `docker version` with
  `DOCKER_HOST` pointing at a socket that does not exist.
- `powershell_error.clixml.txt`: stderr of a PowerShell probe that fails, in the
  CLIXML form PowerShell uses with `-EncodedCommand`.
- `wsl_unknown_distribution.utf16le.bin`: what `wsl.exe` prints for a
  distribution that is not registered.

`capture.py` records all of them again (read-only commands; it needs the same
kind of machine). Tests assert on the numbers in these files, so the expected
values in the tests need updating after a new capture.

`synthetic/` holds hand-written variants for situations that workstation cannot
produce: a second GPU with unreadable values, the older `nvidia-smi --version`
layout, a missing NVIDIA driver, a `.wslconfig` with limits, an ARM
`/proc/cpuinfo`, odd `os-release` quoting, and `df` on a native Docker host.
They follow the documented formats but were not recorded from a real machine.

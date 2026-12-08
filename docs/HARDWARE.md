# Hardware and software environment

Generated 2026-12-08 07:21:11 UTC by `python -m cascadebench.hardware` in 4.5 s, for the repository at `<repo>` (the user name in paths was replaced by hand with `<repo>`, `~` and `<user>` before this file was committed; the generator writes real paths).

Sizes are binary: 1 GiB is 2^30 bytes and 1 MiB is 2^20 bytes. A value shown as `unavailable` could not be read, and the reason follows it; no value is guessed. Free memory, free disk space, GPU memory in use, temperature and utilisation, and image and container counts are a snapshot taken at the time above.

## Findings

0 fail, 2 warn, 16 ok. A `fail` is an expectation that is not met and makes the command exit non-zero. A `warn` is something that differs from the plan or could not be verified.

| Status | Check | Finding |
| --- | --- | --- |
| WARN | `wsl.memory` | The WSL 2 VM has 39.17 GiB of memory, 62% of the host's 63.46 GiB, with memory=40GB set in .wslconfig; Linux and Docker workloads cannot use the expected 64 GiB. |
| WARN | `disk.windows_drive_c` | The filesystems holding the repository and Docker's data root report 909.6 GiB and 932.7 GiB free, but they are virtual disk files that grow on Windows drive C:, which has only 663.1 GiB free in total. |
| ok | `architecture` | The architecture is x86_64, as expected. |
| ok | `wsl2` | This system runs under WSL 2: kernel release 6.6.87.2-microsoft-standard-WSL2 is a Microsoft WSL 2 kernel. |
| ok | `distribution` | The Linux distribution is Ubuntu 26.04 LTS, matching the expected 'ubuntu'. |
| ok | `gpu.name` | GPU 0 is NVIDIA GeForce RTX 5090, matching the expected 'RTX 5090'. |
| ok | `gpu.vram` | GPU 0 reports 32607 MiB of VRAM (31.84 GiB), 0.5% under the nominal 32 GiB and within the 3% tolerance for memory the driver does not expose. |
| ok | `gpu.vram_in_use` | GPU 0 had 1540 MiB of VRAM in use when this report was taken, leaving 31067 MiB for workloads. |
| ok | `host.ram` | The host has 64.00 GiB of RAM installed (63.46 GiB usable by Windows), meeting the 64 GiB minimum. |
| ok | `docker` | Docker Engine 29.9.2 is reachable (Docker Desktop 4.97.0 (244584)). |
| ok | `docker.platform` | The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected 'Docker Desktop', and reports this WSL 2 system's kernel (6.6.87.2-microsoft-standard-WSL2), consistent with a WSL 2 backend shared with this distribution. |
| ok | `wsl.processors` | The WSL 2 VM has all 24 of the host's logical processors. |
| ok | `docker.resources` | Docker sees 24 CPUs and 39.17 GiB of memory, the same as this Linux system. |
| ok | `capacity.concurrency` | Memory allows at most 7 concurrent trials: floor((39.17 GiB from Docker daemon and Linux MemTotal - 8 GiB headroom) / 4 GiB per trial) = 7. |
| ok | `disk.repository` | The filesystem holding the repository (ext4 on /dev/sdd) reports 909.6 GiB free. |
| ok | `disk.docker` | The filesystem holding Docker's data root (ext4 on /dev/sde) reports 932.7 GiB free. |
| ok | `host.power` | On AC power Windows never sleeps or hibernates on idle, so long unattended runs are not suspended. |
| ok | `collection` | No value in this report is marked unavailable. |

## Expected specification and capacity inputs

| Item | Value |
| --- | --- |
| Expected GPU | name contains 'RTX 5090' |
| Expected minimum VRAM | 32 GiB |
| Expected minimum host RAM | 64 GiB |
| Expected architecture | x86_64 |
| Expected Linux distribution | os-release ID is 'ubuntu' |
| WSL 2 required | yes |
| Docker required | yes |
| Expected Docker platform | name contains 'Docker Desktop' |
| Tolerance on nominal capacities | 3% |
| Memory headroom kept free | 8 GiB |
| Memory limit per trial | 4 GiB |
| Upper bound on concurrent trials (memory only) | 7 = floor((39.17 GiB - 8 GiB) / 4 GiB), memory from Docker daemon and Linux MemTotal |

## Linux view

| Item | Value |
| --- | --- |
| Distribution | Ubuntu 26.04 LTS |
| Kernel | `6.6.87.2-microsoft-standard-WSL2` |
| Architecture | `x86_64` |
| WSL 2 | yes (kernel release 6.6.87.2-microsoft-standard-WSL2 is a Microsoft WSL 2 kernel) |
| WSL distribution name | Ubuntu |
| CPU model | Intel(R) Core(TM) Ultra 9 285K |
| Logical CPUs | 24 |
| Memory total | 39.17 GiB (42,056,421,376 bytes) |
| Memory available | 37.33 GiB |
| Swap total | 10.00 GiB (10,737,418,240 bytes) |
| Swap free | 10.00 GiB |

## Windows host

| Item | Value |
| --- | --- |
| Edition | Microsoft Windows 11 Home |
| Version | 10.0.26300 |
| Build | 26300.10075 |
| Display version | 26H2 |
| OS architecture | 64-bit |
| System | Alienware Area-51 AAT2250 |
| CPU | Intel(R) Core(TM) Ultra 9 285K |
| CPU cores | 24 |
| Logical processors | 24 |
| Physical memory usable by Windows | 63.46 GiB (68,135,153,664 bytes) |
| Physical memory installed | 64.00 GiB (68,719,476,736 bytes): 2 x 32.00 GiB DDR5 at 6400 MT/s |
| Physical disk 0 | PC811 SK hynix 2048GB: SSD, NVMe, 1907.73 GiB (2048.41 GB decimal) |
| System drive | C: |
| System drive filesystem | NTFS |
| System drive size | 1881.28 GiB (2,020,010,356,736 bytes) |
| System drive free | 663.09 GiB (711,989,313,536 bytes) |
| Page file size | 15.14 GiB (system managed) |
| Page file path | `C:\pagefile.sys` |
| Sleep after, on AC power | never |
| Hibernate after, on AC power | never |
| WSL version | 2.5.9.0 |
| Kernel version reported by wsl.exe | 6.6.87.2-1 |

## WSL resource limits

| Item | Value |
| --- | --- |
| .wslconfig path | `C:\Users\<user>\.wslconfig` |
| .wslconfig | exists |
| Limits come from | .wslconfig sets memory; WSL defaults for the rest |
| Configured memory | 40GB (40.00 GiB (42,949,672,960 bytes)) |
| Configured processors | not set |
| Configured swap | not set |
| Memory seen in the VM | 39.17 GiB (42,056,421,376 bytes), 61.7% of the 63.46 GiB usable by Windows |
| Processors seen in the VM | 24 (host has 24) |
| Swap seen in the VM | 10.00 GiB (10,737,418,240 bytes) |

## Disks

| Item | Repository root | Docker data root |
| --- | --- | --- |
| Path | `<repo>` | `/var/lib/docker` |
| Measured in | this Linux system | WSL distribution docker-desktop (Docker Desktop VM) |
| Device | `/dev/sdd` | `/dev/sde` |
| Filesystem type | ext4 | ext4 |
| Size | 1006.9 GiB | 1006.9 GiB |
| Used | 46.0 GiB | 23.0 GiB |
| Free for non-root users | 909.6 GiB | 932.7 GiB |
| Mount point | `/` | `/tmp/docker-desktop-root/var/lib` |
| Windows file backing it | `C:\Users\<user>\AppData\Local\wsl\{c50f9ebd-5594-4f37-b9eb-e03c57b5b0df}\ext4.vhdx` | `C:\Users\<user>\AppData\Local\Docker\wsl\disk\docker_data.vhdx` |
| Current size of that file | 53.9 GiB | 43.7 GiB |
| Windows drive holding it | C: | C: |
| Free on that Windows drive | 663.1 GiB | 663.1 GiB |

## GPU

| Item | Value |
| --- | --- |
| GPU 0 name | NVIDIA GeForce RTX 5090 |
| GPU 0 driver version | 621.24 |
| GPU 0 VRAM total | 32607 MiB (31.84 GiB) |
| GPU 0 VRAM used | 1540 MiB |
| GPU 0 temperature | 35 °C |
| GPU 0 utilisation | 0 % |
| nvidia-smi version | 620.73.02 |
| NVML version | 620.73 |
| CUDA version reported by nvidia-smi | 13.5 |

## Docker

| Item | Value |
| --- | --- |
| Client version | 29.9.2 |
| Server version | 29.9.2 |
| Platform | Docker Desktop 4.97.0 (244584) |
| Operating system | Docker Desktop |
| Kernel | `6.6.87.2-microsoft-standard-WSL2` |
| Architecture | `x86_64` |
| CPUs | 24 |
| Memory | 39.17 GiB (42,056,421,376 bytes) |
| Storage driver | overlayfs |
| Runtimes | io.containerd.runc.v2, nvidia, runc |
| Default runtime | runc |
| Cgroup version | 2 |
| Data root | `/var/lib/docker` |
| Compose version | v5.6.1 |
| buildx version | v0.38.1 |
| Images | 10 |
| Containers | 3 (2 running, 0 paused, 1 stopped) |

## Tools

| Tool | Version |
| --- | --- |
| Python | CPython 3.13.18 |
| Python executable | `<repo>/.venv/bin/python` |
| uv | 0.13.13 |
| Harbor | 0.28.0 |
| git | 2.53.0 |

## I/O test

Not run. Pass `--io-test` to measure sequential write and read speed.

## How each area is read

These sources are only read, and every command runs with a timeout. The optional I/O test is the one step that writes: a temporary file in the repository's `.scratch` directory, unlinked as soon as it is created so that nothing can stay behind. To refresh this record, run `scripts/diagnose.sh --markdown docs/HARDWARE.md` from the repository root.

| Area | Source |
| --- | --- |
| Linux view | uname, /etc/os-release, /proc/cpuinfo, /proc/meminfo; the WSL distribution name from the WSL_DISTRO_NAME variable, or from wslpath when it is not set |
| Windows host | powershell.exe through WSL interop: Win32_OperatingSystem, Win32_ComputerSystem, Win32_Processor, Win32_PhysicalMemory, MSFT_PhysicalDisk, Win32_LogicalDisk, Win32_PageFileUsage, the Windows NT CurrentVersion registry key and powercfg /query; wsl.exe --version |
| WSL resource limits | %USERPROFILE%\\.wslconfig read through powershell.exe (never written); VM figures from the Linux view, host figures from the Windows host view |
| Disks | df -PTk for the repository; for Docker Desktop, df -PTk inside the docker-desktop WSL distribution; virtual disk files from the Lxss registry key and the Docker Desktop data folder, and drive free space from Win32_LogicalDisk, through powershell.exe |
| GPU | nvidia-smi --query-gpu and nvidia-smi --version |
| Docker | docker info and docker version in JSON format |
| Tools | the running interpreter; uv, harbor and git with --version |

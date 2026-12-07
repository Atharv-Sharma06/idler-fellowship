# Hardware and software environment

Generated 2026-12-05 23:00:23 UTC by `python -m cascadebench.hardware` in 3.9 s, for the repository at `/home/atharv/projects/CascadeBench`.

Sizes are binary: 1 GiB is 2^30 bytes and 1 MiB is 2^20 bytes. A value shown as `unavailable` could not be read, and the reason follows it; no value is guessed. Free memory, free disk space, GPU memory in use, temperature and utilisation, and image and container counts are a snapshot taken at the time above.

## Findings

0 fail, 2 warn, 16 ok. A `fail` is an expectation that is not met and makes the command exit non-zero. A `warn` is something that differs from the plan or could not be verified.

| Status | Check | Finding |
| --- | --- | --- |
| WARN | `wsl.memory` | The WSL 2 VM has 31.07 GiB of memory, 49% of the host's 63.46 GiB, because no .wslconfig exists and WSL's default limit applies (half of host RAM); Linux and Docker workloads cannot use the expected 64 GiB. |
| WARN | `disk.windows_drive_c` | The filesystems holding the repository and Docker's data root report 911.7 GiB and 934.8 GiB free, but they are virtual disk files that grow on Windows drive C:, which has only 711.5 GiB free in total. |
| ok | `architecture` | The architecture is x86_64, as expected. |
| ok | `wsl2` | This system runs under WSL 2: kernel release 6.6.87.2-microsoft-standard-WSL2 is a Microsoft WSL 2 kernel. |
| ok | `distribution` | The Linux distribution is Ubuntu 26.04 LTS, matching the expected 'ubuntu'. |
| ok | `gpu.name` | GPU 0 is NVIDIA GeForce RTX 5090, matching the expected 'RTX 5090'. |
| ok | `gpu.vram` | GPU 0 reports 32607 MiB of VRAM (31.84 GiB), 0.5% under the nominal 32 GiB and within the 3% tolerance for memory the driver does not expose. |
| ok | `gpu.vram_in_use` | GPU 0 had 1952 MiB of VRAM in use when this report was taken, leaving 30655 MiB for workloads. |
| ok | `host.ram` | The host has 64.00 GiB of RAM installed (63.46 GiB usable by Windows), meeting the 64 GiB minimum. |
| ok | `docker` | Docker Engine 29.9.2 is reachable (Docker Desktop 4.97.0 (244584)). |
| ok | `docker.platform` | The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected 'Docker Desktop', and reports this WSL 2 system's kernel (6.6.87.2-microsoft-standard-WSL2), consistent with a WSL 2 backend shared with this distribution. |
| ok | `wsl.processors` | The WSL 2 VM has all 24 of the host's logical processors. |
| ok | `docker.resources` | Docker sees 24 CPUs and 31.07 GiB of memory, the same as this Linux system. |
| ok | `capacity.concurrency` | Memory allows at most 5 concurrent trials: floor((31.07 GiB from Docker daemon and Linux MemTotal - 8 GiB headroom) / 4 GiB per trial) = 5. |
| ok | `disk.repository` | The filesystem holding the repository (ext4 on /dev/sdd) reports 911.7 GiB free. |
| ok | `disk.docker` | The filesystem holding Docker's data root (ext4 on /dev/sde) reports 934.8 GiB free. |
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
| Upper bound on concurrent trials (memory only) | 5 = floor((31.07 GiB - 8 GiB) / 4 GiB), memory from Docker daemon and Linux MemTotal |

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
| Memory total | 31.07 GiB (33,363,726,336 bytes) |
| Memory available | 29.98 GiB |
| Swap total | 8.00 GiB (8,589,934,592 bytes) |
| Swap free | 7.80 GiB |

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
| System drive free | 711.53 GiB (763,994,947,584 bytes) |
| Page file size | 4.00 GiB (system managed) |
| Page file path | `C:\pagefile.sys` |
| Sleep after, on AC power | never |
| Hibernate after, on AC power | never |
| WSL version | 2.5.9.0 |
| Kernel version reported by wsl.exe | 6.6.87.2-1 |

## WSL resource limits

| Item | Value |
| --- | --- |
| .wslconfig path | `C:\Users\athar\.wslconfig` |
| .wslconfig | does not exist |
| Limits come from | WSL defaults (no .wslconfig) |
| Configured memory | not set (no .wslconfig) |
| Configured processors | not set (no .wslconfig) |
| Configured swap | not set (no .wslconfig) |
| Memory seen in the VM | 31.07 GiB (33,363,726,336 bytes), 49.0% of the 63.46 GiB usable by Windows |
| Processors seen in the VM | 24 (host has 24) |
| Swap seen in the VM | 8.00 GiB (8,589,934,592 bytes) |

## Disks

| Item | Repository root | Docker data root |
| --- | --- | --- |
| Path | `/home/atharv/projects/CascadeBench` | `/var/lib/docker` |
| Measured in | this Linux system | WSL distribution docker-desktop (Docker Desktop VM) |
| Device | `/dev/sdd` | `/dev/sde` |
| Filesystem type | ext4 | ext4 |
| Size | 1006.9 GiB | 1006.9 GiB |
| Used | 43.9 GiB | 20.8 GiB |
| Free for non-root users | 911.7 GiB | 934.8 GiB |
| Mount point | `/` | `/tmp/docker-desktop-root/var/lib` |
| Windows file backing it | `C:\Users\athar\AppData\Local\wsl\{c50f9ebd-5594-4f37-b9eb-e03c57b5b0df}\ext4.vhdx` | `C:\Users\athar\AppData\Local\Docker\wsl\disk\docker_data.vhdx` |
| Current size of that file | 45.2 GiB | 23.0 GiB |
| Windows drive holding it | C: | C: |
| Free on that Windows drive | 711.5 GiB | 711.5 GiB |

## GPU

| Item | Value |
| --- | --- |
| GPU 0 name | NVIDIA GeForce RTX 5090 |
| GPU 0 driver version | 621.24 |
| GPU 0 VRAM total | 32607 MiB (31.84 GiB) |
| GPU 0 VRAM used | 1952 MiB |
| GPU 0 temperature | 38 °C |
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
| Memory | 31.07 GiB (33,363,726,336 bytes) |
| Storage driver | overlayfs |
| Runtimes | io.containerd.runc.v2, nvidia, runc |
| Default runtime | runc |
| Cgroup version | 2 |
| Data root | `/var/lib/docker` |
| Compose version | v5.6.1 |
| buildx version | v0.38.1 |
| Images | 8 |
| Containers | 0 (0 running, 0 paused, 0 stopped) |

## Tools

| Tool | Version |
| --- | --- |
| Python | CPython 3.13.18 |
| Python executable | `/home/atharv/projects/CascadeBench/.venv/bin/python` |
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

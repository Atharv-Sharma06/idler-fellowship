"""Expectation checks and capacity findings of cascadebench.hardware."""

import re

import pytest

from cascadebench import hardware as hw

GIB = 1 << 30


def evaluate(report: hw.HardwareReport, **overrides) -> dict[str, hw.Finding]:
    """Findings by check id for the healthy report with some areas replaced."""
    areas = {
        "linux": report.linux,
        "windows": report.windows,
        "wsl_limits": report.wsl_limits,
        "disks": report.disks,
        "gpu": report.gpu,
        "docker": report.docker,
        "tools": report.tools,
        "expected": report.expected,
    }
    areas.update(overrides)
    findings = hw.evaluate_expectations(**areas)
    by_check = {finding.check: finding for finding in findings}
    assert len(by_check) == len(findings), "check ids are unique"
    return by_check


def gpu_with(report: hw.HardwareReport, kit, **changes) -> hw.GpuInfo:
    device = {**report.gpu.gpus[0].model_dump(), **changes}
    return kit.amend(report.gpu, gpus=[device])


# --------------------------------------------------------------------------
# The healthy workstation
# --------------------------------------------------------------------------


def test_healthy_workstation_has_no_failures_and_two_warnings(healthy_report):
    statuses = {check: finding.status for check, finding in evaluate(healthy_report).items()}
    assert statuses == {
        "architecture": "ok",
        "wsl2": "ok",
        "distribution": "ok",
        "gpu.name": "ok",
        "gpu.vram": "ok",
        "gpu.vram_in_use": "ok",
        "host.ram": "ok",
        "docker": "ok",
        "docker.platform": "ok",
        "wsl.memory": "warn",
        "wsl.processors": "ok",
        "docker.resources": "ok",
        "capacity.concurrency": "ok",
        "disk.repository": "ok",
        "disk.docker": "ok",
        "disk.windows_drive_c": "warn",
        "host.power": "ok",
        "collection": "ok",
    }


def test_healthy_workstation_messages(healthy_report):
    findings = evaluate(healthy_report)
    assert findings["architecture"].message == "The architecture is x86_64, as expected."
    assert findings["distribution"].message == (
        "The Linux distribution is Ubuntu 26.04 LTS, matching the expected 'ubuntu'."
    )
    assert findings["docker.platform"].message == (
        "The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected "
        "'Docker Desktop', and reports this WSL 2 system's kernel "
        "(6.6.87.2-microsoft-standard-WSL2), consistent with a WSL 2 backend shared with "
        "this distribution."
    )
    assert findings["gpu.name"].message == (
        "GPU 0 is NVIDIA GeForce RTX 5090, matching the expected 'RTX 5090'."
    )
    assert findings["gpu.vram"].message == (
        "GPU 0 reports 32607 MiB of VRAM (31.84 GiB), 0.5% under the nominal 32 GiB and within "
        "the 3% tolerance for memory the driver does not expose."
    )
    assert findings["gpu.vram_in_use"].message == (
        "GPU 0 had 1961 MiB of VRAM in use when this report was taken, "
        "leaving 30646 MiB for workloads."
    )
    assert findings["host.ram"].message == (
        "The host has 64.00 GiB of RAM installed (63.46 GiB usable by Windows), "
        "meeting the 64 GiB minimum."
    )
    assert findings["docker"].message == (
        "Docker Engine 29.9.2 is reachable (Docker Desktop 4.97.0 (244584))."
    )
    assert findings["wsl.memory"].message == (
        "The WSL 2 VM has 31.07 GiB of memory, 49% of the host's 63.46 GiB, because no "
        ".wslconfig exists and WSL's default limit applies (half of host RAM); Linux and "
        "Docker workloads cannot use the expected 64 GiB."
    )
    assert findings["wsl.processors"].message == (
        "The WSL 2 VM has all 24 of the host's logical processors."
    )
    assert findings["docker.resources"].message == (
        "Docker sees 24 CPUs and 31.07 GiB of memory, the same as this Linux system."
    )
    assert findings["capacity.concurrency"].message == (
        "Memory allows at most 5 concurrent trials: floor((31.07 GiB from Docker daemon and "
        "Linux MemTotal - 8 GiB headroom) / 4 GiB per trial) = 5."
    )
    assert findings["disk.repository"].message == (
        "The filesystem holding the repository (ext4 on /dev/sdd) reports 911.8 GiB free."
    )
    assert findings["disk.docker"].message == (
        "The filesystem holding Docker's data root (ext4 on /dev/sde) reports 934.8 GiB free."
    )
    assert findings["disk.windows_drive_c"].message == (
        "The filesystems holding the repository and Docker's data root report 911.8 GiB and "
        "934.8 GiB free, but they are virtual disk files that grow on Windows drive C:, which "
        "has only 720.7 GiB free in total."
    )
    assert findings["host.power"].message == (
        "On AC power Windows never sleeps or hibernates on idle, so long unattended runs are "
        "not suspended."
    )
    assert findings["collection"].message == "No value in this report is marked unavailable."


def test_every_message_is_one_sentence(healthy_report, kit):
    variants = [
        evaluate(healthy_report),
        evaluate(
            healthy_report,
            gpu=hw.GpuInfo(available=False, reason="nvidia-smi: command not found"),
            docker=hw.DockerInfo(available=False, reason="docker: command not found"),
            windows=hw.WindowsHostInfo(available=False, reason="powershell.exe: command not found"),
            linux=kit.amend(
                healthy_report.linux, architecture="aarch64", is_wsl=False, is_wsl2=False
            ),
        ),
        # Not the expected distribution, and a Docker engine that is not Docker Desktop.
        evaluate(
            healthy_report,
            linux=kit.amend(
                healthy_report.linux,
                distribution="Debian GNU/Linux 13 (trixie)",
                distribution_id="debian",
            ),
            docker=kit.amend(
                healthy_report.docker,
                platform_name="Docker Engine - Community",
                operating_system="Debian GNU/Linux 13 (trixie)",
            ),
        ),
        # Docker Desktop that is not in this WSL 2 VM, and an unreadable distribution.
        evaluate(
            healthy_report,
            linux=kit.amend(
                healthy_report.linux,
                distribution=None,
                distribution_id=None,
                unavailable={"distribution_id": "no ID in /etc/os-release"},
            ),
            docker=kit.amend(healthy_report.docker, kernel_version="6.10.14-linuxkit"),
        ),
        # A daemon that reports neither its platform nor its kernel.
        evaluate(
            healthy_report,
            docker=kit.amend(
                healthy_report.docker,
                platform_name=None,
                operating_system=None,
                kernel_version=None,
            ),
        ),
        evaluate(healthy_report, docker=kit.amend(healthy_report.docker, kernel_version=None)),
    ]
    for findings in variants:
        for finding in findings.values():
            assert finding.status in {"ok", "warn", "fail"}
            assert "\n" not in finding.message
            assert finding.message.endswith(".")
            assert finding.message[0].isupper()
            # One sentence: no full stop followed by a new capitalised sentence.
            assert not re.search(r"[a-z)]\. [A-Z]", finding.message), finding.message


def test_defaults_describe_the_planned_workstation():
    spec = hw.ExpectedSpec()
    assert spec.gpu_name_contains == "RTX 5090"
    assert spec.min_vram_gib == 32
    assert spec.min_host_ram_gib == 64
    assert spec.architecture == "x86_64"
    assert spec.distribution_id == "ubuntu"
    assert spec.require_wsl2 is True
    assert spec.require_docker is True
    assert spec.docker_platform_contains == "Docker Desktop"


def test_expected_spec_rejects_impossible_values():
    with pytest.raises(ValueError):
        hw.ExpectedSpec(per_trial_memory_gib=0)
    with pytest.raises(ValueError):
        hw.ExpectedSpec(memory_headroom_gib=-1)
    with pytest.raises(ValueError):
        hw.ExpectedSpec(nominal_tolerance=1)
    with pytest.raises(ValueError):
        hw.ExpectedSpec(min_vram=24)
    for name in ("min_vram_gib", "min_host_ram_gib", "memory_headroom_gib", "per_trial_memory_gib"):
        for value in (float("inf"), float("nan")):
            with pytest.raises(ValueError):
                hw.ExpectedSpec(**{name: value})


SIZE_FIELDS = ("min_vram_gib", "min_host_ram_gib", "memory_headroom_gib", "per_trial_memory_gib")


@pytest.mark.parametrize("name", SIZE_FIELDS)
@pytest.mark.parametrize("value", [1e305, 1e300, 2.0**31])
def test_expected_spec_rejects_sizes_that_overflow_a_byte_count(name, value):
    """Regression: 1e305 GiB times 2**30 is infinity as a float and crashed the report."""
    with pytest.raises(ValueError):
        hw.ExpectedSpec(**{name: value})


@pytest.mark.parametrize("value", [1e-10, 5e-324, 0.9 / GIB])
def test_expected_spec_rejects_a_trial_size_below_one_byte(value):
    """Regression: a positive size under one byte became 0 bytes and crashed the report."""
    with pytest.raises(ValueError):
        hw.ExpectedSpec(per_trial_memory_gib=value)


@pytest.mark.parametrize(
    "spec",
    [
        hw.ExpectedSpec(per_trial_memory_gib=1 / GIB),
        hw.ExpectedSpec(per_trial_memory_gib=float(GIB)),
        hw.ExpectedSpec(memory_headroom_gib=float(GIB)),
        hw.ExpectedSpec(min_vram_gib=float(GIB), min_host_ram_gib=float(GIB)),
        hw.ExpectedSpec(memory_headroom_gib=0, per_trial_memory_gib=1 / GIB),
    ],
    ids=[
        "one-byte trials",
        "largest trials",
        "largest headroom",
        "largest minimums",
        "no headroom",
    ],
)
def test_every_size_the_spec_accepts_can_be_evaluated_and_rendered(healthy_report, spec):
    """The extremes the spec allows give findings and a document, never an exception."""
    capacity = hw.estimate_capacity(healthy_report.linux, healthy_report.docker, spec)
    assert capacity.per_trial_bytes >= 1
    assert capacity.max_concurrent_trials is not None and capacity.max_concurrent_trials >= 0
    findings = evaluate(healthy_report, expected=spec)
    assert findings["capacity.concurrency"].status in {"ok", "fail"}
    report = healthy_report.model_copy(
        update={"expected": spec, "capacity": capacity, "findings": list(findings.values())}
    )
    assert "concurrent trials" in report.to_markdown()
    assert hw.HardwareReport.model_validate_json(report.to_json()).capacity == capacity


def test_evaluate_uses_the_default_spec_when_none_is_given(healthy_report):
    findings = hw.evaluate_expectations(
        linux=healthy_report.linux,
        windows=healthy_report.windows,
        wsl_limits=healthy_report.wsl_limits,
        disks=healthy_report.disks,
        gpu=healthy_report.gpu,
        docker=healthy_report.docker,
    )
    assert findings == healthy_report.findings


# --------------------------------------------------------------------------
# Architecture and WSL 2
# --------------------------------------------------------------------------


def test_architecture_mismatch_fails(healthy_report, kit):
    linux = kit.amend(healthy_report.linux, architecture="aarch64")
    finding = evaluate(healthy_report, linux=linux)["architecture"]
    assert finding.status == "fail"
    assert finding.message == "The architecture is aarch64, but x86_64 was expected."


@pytest.mark.parametrize("wanted", ["amd64", "x86-64", "X86_64", "x64"])
def test_architecture_aliases_are_accepted(healthy_report, wanted):
    spec = hw.ExpectedSpec(architecture=wanted)
    assert evaluate(healthy_report, expected=spec)["architecture"].status == "ok"


def test_architecture_unknown_is_a_warning(healthy_report, kit):
    linux = kit.amend(
        healthy_report.linux,
        architecture=None,
        unavailable={"architecture": "uname: command not found"},
    )
    finding = evaluate(healthy_report, linux=linux)["architecture"]
    assert finding.status == "warn"
    assert "uname: command not found" in finding.message
    assert "unverified" in finding.message


def test_not_wsl_fails_when_wsl2_is_required(healthy_report, kit):
    linux = kit.amend(
        healthy_report.linux,
        is_wsl=False,
        is_wsl2=False,
        wsl_evidence="kernel release 6.14.0-37-generic is not a Microsoft kernel",
    )
    finding = evaluate(healthy_report, linux=linux)["wsl2"]
    assert finding.status == "fail"
    assert finding.message.startswith("WSL 2 is required, but this system is not WSL:")


def test_wsl1_fails_and_says_so(healthy_report, kit):
    linux = kit.amend(healthy_report.linux, is_wsl=True, is_wsl2=False)
    finding = evaluate(healthy_report, linux=linux)["wsl2"]
    assert finding.status == "fail"
    assert "this system is WSL 1" in finding.message


def test_not_wsl_is_fine_when_wsl2_is_not_required(healthy_report, kit):
    linux = kit.amend(healthy_report.linux, is_wsl=False, is_wsl2=False)
    spec = hw.ExpectedSpec(require_wsl2=False)
    finding = evaluate(healthy_report, linux=linux, expected=spec)["wsl2"]
    assert finding.status == "ok"
    assert "WSL 2 is not required" in finding.message


def test_wsl_status_unknown_is_a_warning(healthy_report, kit):
    linux = kit.amend(healthy_report.linux, is_wsl=None, is_wsl2=None, wsl_evidence=None)
    assert evaluate(healthy_report, linux=linux)["wsl2"].status == "warn"


# --------------------------------------------------------------------------
# Linux distribution
#
# Regression: "Ubuntu on WSL 2" was expected, but only "WSL 2" was checked, so
# another distribution passed without a word.
# --------------------------------------------------------------------------


def debian(report: hw.HardwareReport, kit) -> hw.LinuxInfo:
    return kit.amend(
        report.linux,
        distribution="Debian GNU/Linux 13 (trixie)",
        distribution_id="debian",
        distribution_version="13",
    )


def test_another_distribution_fails(healthy_report, kit):
    findings = evaluate(healthy_report, linux=debian(healthy_report, kit))
    assert findings["distribution"].status == "fail"
    assert findings["distribution"].message == (
        "The Linux distribution is Debian GNU/Linux 13 (trixie) (ID debian), "
        "but 'ubuntu' was expected."
    )
    assert findings["wsl2"].status == "ok", "being on WSL 2 does not make it Ubuntu"


def test_distribution_match_ignores_case_and_surrounding_space(healthy_report):
    spec = hw.ExpectedSpec(distribution_id=" Ubuntu ")
    finding = evaluate(healthy_report, expected=spec)["distribution"]
    assert finding.status == "ok"
    assert finding.message == (
        "The Linux distribution is Ubuntu 26.04 LTS, matching the expected 'ubuntu'."
    )


def test_a_derivative_is_not_the_distribution(healthy_report, kit):
    """ID is compared, not ID_LIKE: a derivative is a different environment to describe."""
    linux = kit.amend(
        healthy_report.linux, distribution="Linux Mint 22", distribution_id="linuxmint"
    )
    assert evaluate(healthy_report, linux=linux)["distribution"].status == "fail"


def test_any_distribution_passes_when_none_is_expected(healthy_report, kit):
    spec = hw.ExpectedSpec(distribution_id="")
    findings = evaluate(healthy_report, linux=debian(healthy_report, kit), expected=spec)
    assert "distribution" not in findings
    assert not any(finding.status == "fail" for finding in findings.values())


def test_the_expected_distribution_can_be_changed(healthy_report, kit):
    spec = hw.ExpectedSpec(distribution_id="debian")
    assert evaluate(healthy_report, expected=spec)["distribution"].status == "fail"
    linux = debian(healthy_report, kit)
    assert evaluate(healthy_report, linux=linux, expected=spec)["distribution"].status == "ok"


def test_unreadable_distribution_is_a_warning_not_a_guess(healthy_report, kit):
    linux = kit.amend(
        healthy_report.linux,
        distribution=None,
        distribution_id=None,
        unavailable={
            "distribution": "cat: /etc/os-release: No such file or directory",
            "distribution_id": "cat: /etc/os-release: No such file or directory",
        },
    )
    finding = evaluate(healthy_report, linux=linux)["distribution"]
    assert finding.status == "warn"
    assert finding.message == (
        "The Linux distribution could not be read (cat: /etc/os-release: No such file or "
        "directory), so the expected 'ubuntu' is unverified."
    )


def test_distribution_without_a_pretty_name_is_named_by_its_id(healthy_report, kit):
    linux = kit.amend(
        healthy_report.linux,
        distribution=None,
        unavailable={"distribution": "no PRETTY_NAME or NAME in /etc/os-release"},
    )
    assert evaluate(healthy_report, linux=linux)["distribution"].message == (
        "The Linux distribution is ubuntu, matching the expected 'ubuntu'."
    )


# --------------------------------------------------------------------------
# GPU
# --------------------------------------------------------------------------


def test_missing_gpu_fails(healthy_report):
    gpu = hw.GpuInfo(available=False, reason="nvidia-smi: command not found")
    findings = evaluate(healthy_report, gpu=gpu)
    assert findings["gpu.name"].status == "fail"
    assert findings["gpu.name"].message == (
        "No GPU could be read (nvidia-smi: command not found), but a GPU matching 'RTX 5090' "
        "with at least 32 GiB of VRAM was expected."
    )
    assert "gpu.vram" not in findings


def test_no_gpu_is_fine_when_none_is_expected(healthy_report):
    gpu = hw.GpuInfo(available=False, reason="nvidia-smi: command not found")
    spec = hw.ExpectedSpec(gpu_name_contains="", min_vram_gib=0)
    finding = evaluate(healthy_report, gpu=gpu, expected=spec)["gpu.name"]
    assert finding.status == "ok"
    assert finding.message.endswith("and none was expected.")


def test_wrong_gpu_model_fails(healthy_report, kit):
    gpu = gpu_with(healthy_report, kit, name="NVIDIA GeForce RTX 4090", memory_total_mib=24564)
    findings = evaluate(healthy_report, gpu=gpu)
    assert findings["gpu.name"].status == "fail"
    assert findings["gpu.name"].message == (
        "The GPU is NVIDIA GeForce RTX 4090, which does not match the expected 'RTX 5090'."
    )
    assert findings["gpu.vram"].status == "fail"
    assert findings["gpu.vram"].message == (
        "GPU 0 has only 24564 MiB of VRAM (23.99 GiB), below the expected 32 GiB."
    )


def test_gpu_name_match_ignores_case_and_looks_at_every_gpu(healthy_report, kit):
    first = {
        **healthy_report.gpu.gpus[0].model_dump(),
        "name": "Intel Arc A380",
        "memory_total_mib": 6144,
    }
    second = {**healthy_report.gpu.gpus[0].model_dump(), "index": 1}
    gpu = kit.amend(healthy_report.gpu, gpus=[first, second])
    findings = evaluate(
        healthy_report, gpu=gpu, expected=hw.ExpectedSpec(gpu_name_contains="rtx 5090")
    )
    assert findings["gpu.name"].status == "ok"
    assert findings["gpu.name"].message == (
        "GPU 1 is NVIDIA GeForce RTX 5090, matching the expected 'rtx 5090'; 2 GPUs are present."
    )
    assert findings["gpu.vram"].message.startswith("GPU 1 reports 32607 MiB")


@pytest.mark.parametrize(
    ("total_mib", "min_gib", "tolerance", "status", "fragment"),
    [
        (32607, 32, 0.03, "ok", "within the 3% tolerance"),
        (32607, 32, 0.0, "fail", "below the expected 32 GiB"),
        (32768, 32, 0.0, "ok", "meeting the 32 GiB minimum"),
        (32607, 24, 0.0, "ok", "meeting the 24 GiB minimum"),
        (31785, 32, 0.03, "ok", "3.0% under the nominal 32 GiB"),
        (31700, 32, 0.03, "fail", "below the expected 32 GiB"),
        (24564, 32, 0.03, "fail", "has only 24564 MiB of VRAM (23.99 GiB)"),
    ],
)
def test_vram_threshold_and_tolerance(
    healthy_report, kit, total_mib, min_gib, tolerance, status, fragment
):
    gpu = gpu_with(healthy_report, kit, memory_total_mib=total_mib)
    spec = hw.ExpectedSpec(min_vram_gib=min_gib, nominal_tolerance=tolerance)
    finding = evaluate(healthy_report, gpu=gpu, expected=spec)["gpu.vram"]
    assert finding.status == status
    assert fragment in finding.message


def test_unreadable_vram_is_a_warning_not_a_guess(healthy_report, kit):
    gpu = gpu_with(
        healthy_report,
        kit,
        memory_total_mib=None,
        unavailable={"memory_total_mib": "nvidia-smi reported [N/A]"},
    )
    findings = evaluate(healthy_report, gpu=gpu)
    assert findings["gpu.vram"].status == "warn"
    assert findings["gpu.vram"].message == (
        "The VRAM of GPU 0 could not be read (nvidia-smi reported [N/A]), so the 32 GiB "
        "minimum is unverified."
    )
    assert "gpu.vram_in_use" not in findings


def test_no_vram_check_without_a_minimum(healthy_report):
    findings = evaluate(healthy_report, expected=hw.ExpectedSpec(min_vram_gib=0))
    assert "gpu.vram" not in findings
    assert findings["gpu.name"].status == "ok"


# --------------------------------------------------------------------------
# Host RAM
# --------------------------------------------------------------------------


def test_host_ram_uses_usable_memory_when_modules_are_unknown(healthy_report, kit):
    windows = kit.amend(healthy_report.windows, memory_installed_bytes=None, memory_modules=[])
    finding = evaluate(healthy_report, windows=windows)["host.ram"]
    assert finding.status == "ok"
    assert finding.message == (
        "The host has 63.46 GiB of RAM usable by Windows, 0.9% under the nominal 64 GiB and "
        "within the 3% tolerance for memory reserved by firmware."
    )


def test_host_ram_usable_memory_fails_without_tolerance(healthy_report, kit):
    windows = kit.amend(healthy_report.windows, memory_installed_bytes=None, memory_modules=[])
    spec = hw.ExpectedSpec(nominal_tolerance=0)
    finding = evaluate(healthy_report, windows=windows, expected=spec)["host.ram"]
    assert finding.status == "fail"
    assert finding.message == (
        "The host has 63.46 GiB of RAM usable by Windows, below the expected 64 GiB."
    )


def test_host_ram_too_small_fails(healthy_report, kit):
    windows = kit.amend(
        healthy_report.windows, memory_installed_bytes=32 * GIB, memory_usable_bytes=int(31.7 * GIB)
    )
    finding = evaluate(healthy_report, windows=windows)["host.ram"]
    assert finding.status == "fail"
    assert finding.message == (
        "The host has 32.00 GiB of RAM installed (31.70 GiB usable by Windows), "
        "below the expected 64 GiB."
    )


def test_host_ram_unverifiable_is_a_warning(healthy_report):
    windows = hw.WindowsHostInfo(
        available=False, reason="Windows host probe failed: powershell.exe: command not found"
    )
    finding = evaluate(healthy_report, windows=windows)["host.ram"]
    assert finding.status == "warn"
    assert finding.message == (
        "Host RAM could not be read (Windows host probe failed: powershell.exe: command not "
        "found), so the 64 GiB minimum is unverified; the Linux side sees 31.07 GiB."
    )


def test_host_ram_on_bare_metal_is_the_linux_memory(healthy_report, kit):
    linux = kit.amend(
        healthy_report.linux, is_wsl=False, is_wsl2=False, memory_total_bytes=int(62.7 * GIB)
    )
    windows = hw.WindowsHostInfo(available=False, reason="not applicable: not running under WSL")
    finding = evaluate(healthy_report, linux=linux, windows=windows)["host.ram"]
    assert finding.status == "ok"
    assert finding.message.startswith(
        "This Linux host has 62.70 GiB of RAM, 2.0% under the nominal 64 GiB"
    )


# --------------------------------------------------------------------------
# Docker
# --------------------------------------------------------------------------


def test_docker_missing_fails_when_required(healthy_report):
    docker = hw.DockerInfo(available=False, reason="docker: command not found")
    findings = evaluate(healthy_report, docker=docker)
    assert findings["docker"].status == "fail"
    assert findings["docker"].message == (
        "Docker is required, but its daemon could not be reached: docker: command not found."
    )
    assert "disk.docker" not in findings, "one finding about Docker being down is enough"
    assert "docker.resources" not in findings


def test_docker_daemon_down_fails_with_the_connection_error(healthy_report, captured):
    docker = hw.parse_docker_info(
        captured("docker_info_daemon_down.json"), captured("docker_info_daemon_down.stderr.txt")
    )
    finding = evaluate(healthy_report, docker=docker)["docker"]
    assert finding.status == "fail"
    assert finding.message.startswith(
        "Docker is required, but its daemon could not be reached: failed to connect to the "
        "docker API at unix:///nonexistent/docker.sock"
    )
    assert "not reachable" not in finding.message, "the reason is not repeated"


def test_docker_missing_is_fine_when_not_required(healthy_report):
    docker = hw.DockerInfo(available=False, reason="docker: command not found")
    spec = hw.ExpectedSpec(require_docker=False)
    finding = evaluate(healthy_report, docker=docker, expected=spec)["docker"]
    assert finding.status == "ok"
    assert "Docker is not required" in finding.message


def test_docker_with_fewer_resources_than_the_vm_is_a_warning(healthy_report, kit):
    docker = kit.amend(healthy_report.docker, cpus=8, memory_bytes=16 * GIB)
    finding = evaluate(healthy_report, docker=docker)["docker.resources"]
    assert finding.status == "warn"
    assert finding.message == (
        "Docker sees 8 CPUs and 16.00 GiB of memory, while this Linux system has 24 CPUs and "
        "31.07 GiB; containers are bound by Docker's figures."
    )


# --------------------------------------------------------------------------
# Docker platform
#
# Regression: "Docker Desktop with WSL 2 integration" was expected, but any
# reachable daemon passed, whatever it was and wherever it ran.
# --------------------------------------------------------------------------


def test_a_docker_engine_that_is_not_docker_desktop_fails(healthy_report, kit):
    docker = kit.amend(
        healthy_report.docker,
        platform_name="Docker Engine - Community",
        operating_system="Ubuntu 26.04 LTS",
    )
    findings = evaluate(healthy_report, docker=docker)
    assert findings["docker"].status == "ok", "the daemon is reachable all the same"
    assert findings["docker.platform"].status == "fail"
    assert findings["docker.platform"].message == (
        "The Docker daemon is Docker Engine - Community on Ubuntu 26.04 LTS, which does not "
        "match the expected 'Docker Desktop'."
    )


def test_docker_desktop_on_another_kernel_is_not_the_wsl2_backend(healthy_report, kit):
    """The Hyper-V backend, or a Docker Desktop on another machine, runs a different kernel."""
    docker = kit.amend(healthy_report.docker, kernel_version="6.10.14-linuxkit")
    finding = evaluate(healthy_report, docker=docker)["docker.platform"]
    assert finding.status == "fail"
    assert finding.message == (
        "The Docker daemon is Docker Desktop 4.97.0 (244584), but it runs kernel "
        "6.10.14-linuxkit while this WSL 2 system runs 6.6.87.2-microsoft-standard-WSL2, so "
        "it is not a WSL 2 backend shared with this distribution."
    )


def test_docker_platform_kernel_is_not_compared_when_wsl2_is_not_required(healthy_report, kit):
    docker = kit.amend(healthy_report.docker, kernel_version="6.10.14-linuxkit")
    spec = hw.ExpectedSpec(require_wsl2=False)
    finding = evaluate(healthy_report, docker=docker, expected=spec)["docker.platform"]
    assert finding.status == "ok"
    assert finding.message == (
        "The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected "
        "'Docker Desktop'."
    )


def test_docker_platform_outside_wsl_is_judged_by_name_only(healthy_report, kit):
    """Not being on WSL 2 is the wsl2 finding's business; it is not reported twice."""
    linux = kit.amend(healthy_report.linux, kernel="6.14.0-37-generic", is_wsl=False, is_wsl2=False)
    findings = evaluate(healthy_report, linux=linux)
    assert findings["wsl2"].status == "fail"
    assert findings["docker.platform"].status == "ok"


def test_docker_platform_with_an_unknown_kernel_is_a_warning(healthy_report, kit):
    docker = kit.amend(
        healthy_report.docker,
        kernel_version=None,
        unavailable={"kernel_version": "docker info did not report it"},
    )
    finding = evaluate(healthy_report, docker=docker)["docker.platform"]
    assert finding.status == "warn"
    assert finding.message == (
        "The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected "
        "'Docker Desktop', but its kernel could not be read (docker info did not report it), "
        "so whether it is a WSL 2 backend shared with this distribution is unverified."
    )


def test_docker_platform_when_wsl_status_is_unknown_is_a_warning(healthy_report, kit):
    """Without knowing whether this is WSL 2, "its WSL 2 backend" cannot be called verified."""
    linux = kit.amend(
        healthy_report.linux,
        kernel=None,
        is_wsl2=None,
        unavailable={"kernel": "uname: command not found", "is_wsl2": "uname: command not found"},
    )
    finding = evaluate(healthy_report, linux=linux)["docker.platform"]
    assert finding.status == "warn"
    assert finding.message == (
        "The Docker daemon is Docker Desktop 4.97.0 (244584), matching the expected "
        "'Docker Desktop', but whether this system is WSL 2 could not be determined, so "
        "whether it is a WSL 2 backend shared with this distribution is unverified."
    )
    spec = hw.ExpectedSpec(require_wsl2=False)
    assert evaluate(healthy_report, linux=linux, expected=spec)["docker.platform"].status == "ok"


def test_unreadable_docker_platform_is_a_warning_not_a_guess(healthy_report, kit):
    docker = kit.amend(
        healthy_report.docker,
        platform_name=None,
        operating_system=None,
        unavailable={
            "platform_name": "docker version did not report it",
            "operating_system": "docker info did not report it",
        },
    )
    finding = evaluate(healthy_report, docker=docker)["docker.platform"]
    assert finding.status == "warn"
    assert finding.message == (
        "The Docker platform could not be read (docker info did not report it), so the "
        "expected 'Docker Desktop' is unverified."
    )


def test_docker_platform_is_recognised_from_either_name(healthy_report, kit):
    only_system = kit.amend(healthy_report.docker, platform_name=None)
    finding = evaluate(healthy_report, docker=only_system)["docker.platform"]
    assert finding.status == "ok"
    assert finding.message.startswith("The Docker daemon is Docker Desktop, matching")

    only_platform = kit.amend(healthy_report.docker, operating_system=None)
    assert evaluate(healthy_report, docker=only_platform)["docker.platform"].status == "ok"


def test_any_docker_platform_passes_when_none_is_expected(healthy_report, kit):
    docker = kit.amend(
        healthy_report.docker,
        platform_name="Docker Engine - Community",
        operating_system="Ubuntu 26.04 LTS",
    )
    spec = hw.ExpectedSpec(docker_platform_contains="")
    findings = evaluate(healthy_report, docker=docker, expected=spec)
    assert "docker.platform" not in findings
    assert findings["docker"].status == "ok"


def test_no_docker_platform_finding_when_the_daemon_is_down(healthy_report, captured):
    docker = hw.parse_docker_info(
        captured("docker_info_daemon_down.json"), captured("docker_info_daemon_down.stderr.txt")
    )
    findings = evaluate(healthy_report, docker=docker)
    assert findings["docker"].status == "fail"
    assert "docker.platform" not in findings, "one finding about Docker being down is enough"


# --------------------------------------------------------------------------
# WSL limits
# --------------------------------------------------------------------------


def limits_with_config(report, kit, text: str, **changes) -> hw.WslLimitsInfo:
    config = hw.parse_wslconfig(text).model_dump()
    return kit.amend(report.wsl_limits, wslconfig_exists=True, wslconfig=config, **changes)


def test_wsl_memory_set_in_wslconfig_is_reported_as_configured(healthy_report, kit):
    limits = limits_with_config(
        healthy_report, kit, "[wsl2]\nmemory=48GB\n", effective_memory_bytes=int(47.0 * GIB)
    )
    finding = evaluate(healthy_report, wsl_limits=limits)["wsl.memory"]
    assert finding.status == "warn", "47 GiB is still short of the expected 64"
    assert finding.message == (
        "The WSL 2 VM has 47.00 GiB of memory, 74% of the host's 63.46 GiB, with memory=48GB "
        "set in .wslconfig; Linux and Docker workloads cannot use the expected 64 GiB."
    )


def test_wsl_memory_is_ok_when_it_meets_the_expectation(healthy_report, kit):
    limits = limits_with_config(
        healthy_report, kit, "[wsl2]\nmemory=48GB\n", effective_memory_bytes=int(47.0 * GIB)
    )
    spec = hw.ExpectedSpec(min_host_ram_gib=48)
    finding = evaluate(healthy_report, wsl_limits=limits, expected=spec)["wsl.memory"]
    assert finding.status == "ok"
    assert finding.message == (
        "The WSL 2 VM has 47.00 GiB of memory, 74% of the host's 63.46 GiB, with memory=48GB "
        "set in .wslconfig."
    )


def test_wsl_memory_with_a_config_that_sets_no_memory(healthy_report, kit):
    limits = limits_with_config(healthy_report, kit, "[wsl2]\nprocessors=24\n")
    message = evaluate(healthy_report, wsl_limits=limits)["wsl.memory"].message
    assert (
        "because .wslconfig does not set memory and WSL's default limit applies (half of host RAM)"
        in message
    )


def test_wsl_memory_does_not_claim_the_half_default_when_the_share_is_not_half(healthy_report, kit):
    limits = kit.amend(healthy_report.wsl_limits, effective_memory_bytes=8 * GIB)
    message = evaluate(healthy_report, wsl_limits=limits)["wsl.memory"].message
    assert "13% of the host's 63.46 GiB" in message
    assert "WSL's default limit applies;" in message
    assert "half of host RAM" not in message


def test_wsl_memory_when_wslconfig_could_not_be_checked(healthy_report, kit):
    limits = kit.amend(
        healthy_report.wsl_limits,
        wslconfig_exists=None,
        wslconfig_path=None,
        unavailable={"wslconfig_exists": "powershell.exe timed out after 60 s"},
    )
    message = evaluate(healthy_report, wsl_limits=limits)["wsl.memory"].message
    assert "and .wslconfig could not be checked (powershell.exe timed out after 60 s)" in message


def test_wsl_memory_without_host_memory_gives_no_share(healthy_report, kit):
    limits = kit.amend(
        healthy_report.wsl_limits, host_memory_bytes=None, memory_fraction_of_host=None
    )
    message = evaluate(healthy_report, wsl_limits=limits)["wsl.memory"].message
    assert message.startswith("The WSL 2 VM has 31.07 GiB of memory, because no .wslconfig exists")
    assert "% of the host" not in message


def test_wsl_processor_limit_is_a_warning(healthy_report, kit):
    limits = limits_with_config(
        healthy_report, kit, "[wsl2]\nprocessors=16\n", effective_processors=16
    )
    finding = evaluate(healthy_report, wsl_limits=limits)["wsl.processors"]
    assert finding.status == "warn"
    assert finding.message == (
        "The WSL 2 VM has 16 of the host's 24 logical processors (processors=16 in .wslconfig)."
    )


def test_no_wsl_findings_outside_wsl(healthy_report, kit):
    linux = kit.amend(healthy_report.linux, is_wsl=False, is_wsl2=False)
    limits = hw.WslLimitsInfo(available=False, reason="not applicable: not running under WSL 2")
    windows = hw.WindowsHostInfo(available=False, reason="not applicable: not running under WSL")
    spec = hw.ExpectedSpec(require_wsl2=False)
    findings = evaluate(
        healthy_report, linux=linux, wsl_limits=limits, windows=windows, expected=spec
    )
    assert "wsl.memory" not in findings
    assert "wsl.processors" not in findings
    assert "host.power" not in findings
    assert findings["collection"].status == "ok", "not-applicable areas are not collection gaps"


# --------------------------------------------------------------------------
# Concurrency bound
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headroom", "per_trial", "count"),
    [(8, 4, 5), (8, 2, 11), (0, 4, 7), (4, 8, 3), (8, 23, 1), (2.5, 1.5, 19)],
)
def test_concurrency_bound_follows_its_two_inputs(healthy_report, headroom, per_trial, count):
    spec = hw.ExpectedSpec(memory_headroom_gib=headroom, per_trial_memory_gib=per_trial)
    capacity = hw.estimate_capacity(healthy_report.linux, healthy_report.docker, spec)
    assert capacity.max_concurrent_trials == count
    assert capacity.memory_bytes == 33363726336
    assert capacity.headroom_bytes == int(headroom * GIB)
    assert capacity.per_trial_bytes == int(per_trial * GIB)

    finding = evaluate(healthy_report, expected=spec)["capacity.concurrency"]
    assert finding.status == "ok"
    noun = "trial" if count == 1 else "trials"
    assert finding.message.startswith(f"Memory allows at most {count} concurrent {noun}: floor(")
    assert (
        f"- {headroom:g} GiB headroom) / {per_trial:g} GiB per trial) = {count}." in finding.message
    )


def test_concurrency_bound_of_zero_fails(healthy_report):
    spec = hw.ExpectedSpec(memory_headroom_gib=8, per_trial_memory_gib=24)
    finding = evaluate(healthy_report, expected=spec)["capacity.concurrency"]
    assert finding.status == "fail"
    assert finding.message == (
        "Memory does not allow even one trial: floor((31.07 GiB from Docker daemon and Linux "
        "MemTotal - 8 GiB headroom) / 24 GiB per trial) = 0."
    )


def test_concurrency_bound_uses_the_smaller_memory(healthy_report, kit):
    docker = kit.amend(healthy_report.docker, memory_bytes=16 * GIB)
    capacity = hw.estimate_capacity(healthy_report.linux, docker, hw.ExpectedSpec())
    assert capacity.memory_bytes == 16 * GIB
    assert capacity.memory_source == "Docker daemon"
    assert capacity.max_concurrent_trials == 2

    linux = kit.amend(healthy_report.linux, memory_total_bytes=12 * GIB)
    capacity = hw.estimate_capacity(linux, healthy_report.docker, hw.ExpectedSpec())
    assert (capacity.memory_source, capacity.max_concurrent_trials) == ("Linux MemTotal", 1)


def test_concurrency_bound_falls_back_to_linux_memory_when_docker_is_down(healthy_report):
    docker = hw.DockerInfo(available=False, reason="docker: command not found")
    capacity = hw.estimate_capacity(healthy_report.linux, docker, hw.ExpectedSpec())
    assert capacity.memory_source == "Linux MemTotal"
    assert capacity.max_concurrent_trials == 5


def test_concurrency_bound_is_unavailable_without_any_memory_figure(healthy_report, kit):
    docker = hw.DockerInfo(available=False, reason="docker: command not found")
    linux = kit.amend(healthy_report.linux, memory_total_bytes=None)
    capacity = hw.estimate_capacity(linux, docker, hw.ExpectedSpec())
    assert capacity.memory_bytes is None
    assert capacity.max_concurrent_trials is None, "no memory figure, no invented bound"

    finding = evaluate(healthy_report, linux=linux, docker=docker)["capacity.concurrency"]
    assert finding.status == "warn"
    assert "could not be derived" in finding.message


# --------------------------------------------------------------------------
# Disks and power
# --------------------------------------------------------------------------


def disks_with(report, kit, repository=None, docker_data_root=None) -> hw.DisksInfo:
    """The healthy disks with fields of either filesystem changed."""
    changes = {}
    if repository is not None:
        changes["repository"] = kit.amend(report.disks.repository, **repository).model_dump()
    if docker_data_root is not None:
        changes["docker_data_root"] = kit.amend(
            report.disks.docker_data_root, **docker_data_root
        ).model_dump()
    return kit.amend(report.disks, **changes)


NO_BACKING = {
    "host_file": None,
    "host_file_bytes": None,
    "host_drive": None,
    "host_drive_free_bytes": None,
    "unavailable": dict.fromkeys(
        ("host_file", "host_file_bytes", "host_drive", "host_drive_free_bytes"),
        "not applicable: not running under WSL 2, so there is no Windows backing file",
    ),
}


def test_windows_drive_with_room_for_both_virtual_disks_is_ok(healthy_report, kit):
    roomy = {"host_drive_free_bytes": 1900 * GIB}
    disks = disks_with(healthy_report, kit, repository=roomy, docker_data_root=roomy)
    finding = evaluate(healthy_report, disks=disks)["disk.windows_drive_c"]
    assert finding.status == "ok"
    assert finding.message == (
        "The filesystems holding the repository and Docker's data root report 911.8 GiB and "
        "934.8 GiB free, and they are virtual disk files that grow on Windows drive C:, which "
        "has 1900.0 GiB free in total."
    )


def test_virtual_disks_that_fit_alone_but_not_together_are_a_warning(healthy_report, kit):
    """1000 GiB covers either filesystem's 912 or 935 GiB, but not both at once."""
    shared = {"host_drive_free_bytes": 1000 * GIB}
    disks = disks_with(healthy_report, kit, repository=shared, docker_data_root=shared)
    finding = evaluate(healthy_report, disks=disks)["disk.windows_drive_c"]
    assert finding.status == "warn"
    assert "which has only 1000.0 GiB free in total" in finding.message


def test_virtual_disks_on_different_windows_drives_are_judged_separately(healthy_report, kit):
    disks = disks_with(
        healthy_report,
        kit,
        docker_data_root={
            "host_file": "D:\\docker\\docker_data.vhdx",
            "host_drive": "D:",
            "host_drive_free_bytes": 3000 * GIB,
        },
    )
    findings = evaluate(healthy_report, disks=disks)
    assert findings["disk.windows_drive_c"].status == "warn"
    assert findings["disk.windows_drive_c"].message == (
        "The filesystem holding the repository reports 911.8 GiB free, but it is a virtual "
        "disk file that grows on Windows drive C:, which has only 720.7 GiB free."
    )
    assert findings["disk.windows_drive_d"].status == "ok"
    assert findings["disk.windows_drive_d"].message == (
        "The filesystem holding Docker's data root reports 934.8 GiB free, and it is a virtual "
        "disk file that grows on Windows drive D:, which has 3000.0 GiB free."
    )


def test_a_fully_allocated_virtual_disk_does_not_need_room_to_grow(healthy_report, kit):
    """A file as large as its filesystem (a fixed-size disk) takes no more of the drive."""
    full_size = healthy_report.disks.docker_data_root.size_bytes
    disks = disks_with(healthy_report, kit, docker_data_root={"host_file_bytes": full_size})
    finding = evaluate(healthy_report, disks=disks)["disk.windows_drive_c"]
    assert finding.message == (
        "The filesystem holding the repository reports 911.8 GiB free, but it is a virtual "
        "disk file that grows on Windows drive C:, which has only 720.7 GiB free."
    ), "only the repository's growing disk is weighed against the drive"

    both_full = {"host_file_bytes": full_size}
    disks = disks_with(healthy_report, kit, repository=both_full, docker_data_root=both_full)
    assert "disk.windows_drive_c" not in evaluate(healthy_report, disks=disks)


def test_disks_without_windows_backing_report_the_filesystem_only(healthy_report, kit):
    disks = disks_with(healthy_report, kit, repository=NO_BACKING, docker_data_root=NO_BACKING)
    findings = evaluate(healthy_report, disks=disks)
    assert findings["disk.repository"].status == "ok"
    assert findings["disk.repository"].message == (
        "The filesystem holding the repository (ext4 on /dev/sdd) reports 911.8 GiB free."
    )
    assert not any(check.startswith("disk.windows_drive") for check in findings)
    assert findings["collection"].status == "ok"


def test_no_windows_drive_finding_when_its_free_space_is_unknown(healthy_report, kit):
    unknown = {
        "host_drive_free_bytes": None,
        "unavailable": {"host_drive_free_bytes": "Win32_LogicalDisk has no fixed drive C:"},
    }
    disks = disks_with(healthy_report, kit, repository=unknown, docker_data_root=unknown)
    findings = evaluate(healthy_report, disks=disks)
    assert not any(check.startswith("disk.windows_drive") for check in findings)
    assert findings["collection"].status == "warn", "the gap is reported instead of a guess"


def test_repository_directly_on_a_windows_drive_has_no_virtual_disk_finding(healthy_report, kit):
    on_windows = {
        "device": "C:\\",
        "filesystem_type": "9p",
        "host_file": None,
        "host_file_bytes": None,
        "free_bytes": 720 * GIB,
        "host_drive_free_bytes": 720 * GIB,
        "unavailable": dict.fromkeys(
            ("host_file", "host_file_bytes"),
            "not applicable: the repository is on Windows drive C:, not in a virtual disk",
        ),
    }
    disks = disks_with(healthy_report, kit, repository=on_windows)
    findings = evaluate(healthy_report, disks=disks)
    assert findings["disk.repository"].message == (
        "The filesystem holding the repository (9p on C:\\) reports 720.0 GiB free."
    )
    assert findings["disk.windows_drive_c"].message.startswith(
        "The filesystem holding Docker's data root reports 934.8 GiB free, but it is a virtual"
    )


def test_unmeasurable_disks_are_warnings(healthy_report, kit):
    repository = hw.FilesystemUsage(available=False, reason="df: command not found", path="/repo")
    data_root = hw.FilesystemUsage(
        available=False,
        reason="df in the WSL distribution docker-desktop failed",
        path="/var/lib/docker",
    )
    disks = hw.DisksInfo(repository=repository, docker_data_root=data_root)
    findings = evaluate(healthy_report, disks=disks)
    assert findings["disk.repository"].status == "warn"
    assert findings["disk.repository"].message == (
        "Free space for the repository could not be measured: df: command not found."
    )
    assert findings["disk.docker"].status == "warn"
    assert findings["disk.docker"].message.startswith(
        "Free space for Docker's data root could not be measured: df in the WSL"
    )
    assert findings["collection"].status == "warn"


@pytest.mark.parametrize(
    ("sleep", "hibernate", "status", "fragment"),
    [
        (0, 0, "ok", "never sleeps or hibernates"),
        (1800, 0, "warn", "Windows sleeps after 30 min of inactivity"),
        (0, 10800, "warn", "Windows hibernates after 180 min of inactivity"),
        (900, 3600, "warn", "sleeps after 15 min and hibernates after 60 min of inactivity"),
        (1800, None, "warn", "Windows sleeps after 30 min of inactivity"),
    ],
)
def test_power_timeouts(healthy_report, kit, sleep, hibernate, status, fragment):
    windows = kit.amend(
        healthy_report.windows, sleep_ac_timeout_s=sleep, hibernate_ac_timeout_s=hibernate
    )
    finding = evaluate(healthy_report, windows=windows)["host.power"]
    assert finding.status == status
    assert fragment in finding.message


def test_power_finding_is_withheld_when_a_timer_is_unknown_and_none_is_active(healthy_report, kit):
    windows = kit.amend(
        healthy_report.windows,
        hibernate_ac_timeout_s=None,
        unavailable={"hibernate_ac_timeout_s": "powercfg reported no AC setting"},
    )
    findings = evaluate(healthy_report, windows=windows)
    assert "host.power" not in findings, "'never hibernates' must not be claimed without the value"
    assert findings["collection"].status == "warn"
    assert "windows.hibernate_ac_timeout_s" in findings["collection"].message


# --------------------------------------------------------------------------
# Collection gaps
# --------------------------------------------------------------------------


def test_gaps_are_listed_by_name(healthy_report, kit):
    tools = kit.amend(
        healthy_report.tools, harbor=None, unavailable={"harbor": "harbor: command not found"}
    )
    gpu = gpu_with(
        healthy_report,
        kit,
        temperature_c=None,
        unavailable={"temperature_c": "nvidia-smi reported [N/A]"},
    )
    finding = evaluate(healthy_report, tools=tools, gpu=gpu)["collection"]
    assert finding.status == "warn"
    assert finding.message == (
        "There are 2 values that could not be read and are marked unavailable below: "
        "gpu.gpus[0].temperature_c, tools.harbor."
    )


def test_a_single_gap_is_singular(healthy_report, kit):
    tools = kit.amend(healthy_report.tools, uv=None, unavailable={"uv": "uv: command not found"})
    message = evaluate(healthy_report, tools=tools)["collection"].message
    assert message == "One value could not be read and is marked unavailable below: tools.uv."


def test_many_gaps_are_abbreviated(healthy_report):
    windows = hw.parse_windows_host({})
    finding = evaluate(healthy_report, windows=windows)["collection"]
    assert finding.status == "warn"
    assert re.search(r"^There are \d+ values that could not be read", finding.message)
    assert re.search(r" and \d+ more\.$", finding.message)


def test_a_whole_area_that_failed_is_one_gap(healthy_report):
    gpu = hw.GpuInfo(available=False, reason="nvidia-smi: command not found")
    message = evaluate(healthy_report, gpu=gpu)["collection"].message
    assert message == "One value could not be read and is marked unavailable below: gpu."


def test_the_io_test_result_is_included_in_the_gaps(healthy_report):
    io_test = hw.IoTestResult(available=False, reason="I/O test failed: No space left on device")
    areas = {
        "linux": healthy_report.linux,
        "windows": healthy_report.windows,
        "wsl_limits": healthy_report.wsl_limits,
        "disks": healthy_report.disks,
        "gpu": healthy_report.gpu,
        "docker": healthy_report.docker,
        "tools": healthy_report.tools,
    }
    findings = hw.evaluate_expectations(**areas, io_test=io_test)
    collection = next(finding for finding in findings if finding.check == "collection")
    assert collection.status == "warn"
    assert "io_test" in collection.message

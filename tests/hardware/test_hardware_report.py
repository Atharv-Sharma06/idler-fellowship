"""The assembled report of cascadebench.hardware: collection, JSON and Markdown."""

import json
import random
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from cascadebench import hardware as hw

GIB = 1 << 30

AREA_HEADINGS = [
    "Linux view",
    "Windows host",
    "WSL resource limits",
    "Disks",
    "GPU",
    "Docker",
    "Tools",
]


def sections(markdown: str) -> dict[str, list[str]]:
    """Lines of each level-2 section, keyed by heading, in document order."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = found.setdefault(line[3:], [])
        elif current is not None:
            current.append(line)
    return found


def cells(row: str) -> list[str]:
    """Cells of one Markdown table row, splitting only on unescaped pipes."""
    assert row.startswith("| ") and row.endswith(" |"), row
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", row[1:-1])]


def tables(lines: list[str]) -> list[list[list[str]]]:
    """Every table in a section as rows of cells, header first, separator dropped."""
    found: list[list[list[str]]] = []
    current: list[list[str]] | None = None
    for line in lines:
        if line.startswith("|"):
            if current is None:
                current = []
                found.append(current)
            if not re.fullmatch(r"\|( --- \|)+", line):
                current.append(cells(line))
        else:
            current = None
    return found


def table_dict(markdown: str, heading: str) -> dict[str, str]:
    """A two-column section table as a dict."""
    (table,) = tables(sections(markdown)[heading])
    return {row[0]: row[1] for row in table[1:]}


# --------------------------------------------------------------------------
# Collection
# --------------------------------------------------------------------------


def test_collect_report_healthy(kit):
    ticks = iter([100.0, 103.456])
    local_time = datetime(2026, 12, 5, 16, 30, 15, 987654, tzinfo=timezone(timedelta(hours=-5)))
    report = hw.collect_report(
        runner=kit.healthy(),
        repo_root=kit.repo,
        environ=kit.wsl_env,
        now=lambda: local_time,
        clock=lambda: next(ticks),
    )
    assert report.schema_version == 1
    assert report.generated_at == datetime(2026, 12, 5, 21, 30, 15, tzinfo=UTC)
    assert report.generated_at.utcoffset() == timedelta(0), "timestamps are stored in UTC"
    assert report.generated_at.microsecond == 0
    assert report.collection_seconds == 3.46
    assert report.repository_root == kit.repo
    assert report.expected == hw.ExpectedSpec()
    assert report.io_test is None
    for area in (
        report.linux,
        report.windows,
        report.wsl_limits,
        report.disks,
        report.gpu,
        report.docker,
        report.tools,
    ):
        assert area.available
    assert report.capacity == hw.CapacityEstimate(
        memory_bytes=33363726336,
        memory_source="Docker daemon and Linux MemTotal",
        headroom_bytes=8 * GIB,
        per_trial_bytes=4 * GIB,
        max_concurrent_trials=5,
    )
    assert not report.has_failures
    assert report.exit_code == 0


def test_default_timestamp_is_now_in_utc(kit):
    before = datetime.now(UTC).replace(microsecond=0)
    report = hw.collect_report(runner=kit.healthy(), repo_root=kit.repo, environ=kit.wsl_env)
    after = datetime.now(UTC)
    assert report.generated_at.tzinfo is not None
    assert before <= report.generated_at <= after
    assert report.collection_seconds >= 0


def test_collect_report_passes_timeouts_to_every_command(kit):
    runner = kit.healthy()
    hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env, timeout=5)
    assert len(runner.calls) >= 18
    for command, timeout in runner.calls:
        expected = 15 if command[0] == "powershell.exe" else 5
        assert timeout == expected, command[:3]


def test_collect_report_runs_only_known_read_only_commands(kit):
    runner = kit.healthy()
    hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env)
    assert set(runner.commands) == set(runner.responses) - {
        hw.WSLPATH_ROOT,
        hw.WSLINFO_VERSION,
        hw.DOCKER_COMPOSE_VERSION,
        hw.DOCKER_BUILDX_VERSION,
    }, "exactly the commands the healthy machine answers, minus the unused fallbacks"


def test_collect_report_outside_wsl_asks_nothing_of_windows(kit, synthetic):
    runner = kit.healthy()
    runner.set(hw.UNAME_RELEASE, kit.ok("6.14.0-37-generic\n"))
    document = json.loads(runner.responses[hw.DOCKER_INFO].stdout)
    document.update(OperatingSystem="Ubuntu 26.04 LTS", KernelVersion="6.14.0-37-generic")
    runner.set(hw.DOCKER_INFO, kit.ok(json.dumps(document)))
    runner.set(hw.df_command("/var/lib/docker"), kit.ok(synthetic("df_native_docker.txt")))
    report = hw.collect_report(
        runner=runner, repo_root=kit.repo, environ={}, expected=hw.ExpectedSpec(require_wsl2=False)
    )
    assert not any(command[0].endswith(".exe") for command in runner.commands)
    assert report.linux.is_wsl is False
    assert report.windows.reason == "not applicable: not running under WSL"
    assert report.wsl_limits.reason == "not applicable: not running under WSL 2"
    assert report.disks.docker_data_root.measured_in == "this Linux system"
    statuses = {finding.check: finding.status for finding in report.findings}
    assert statuses["collection"] == "ok", "what does not apply outside WSL is not a gap"
    assert statuses["wsl2"] == "ok"
    failing = [check for check, status in statuses.items() if status == "fail"]
    assert failing == ["host.ram"], "31 GiB of Linux memory is not the expected 64"
    assert report.exit_code == 1

    markdown = report.to_markdown()
    assert table_dict(markdown, "Windows host") == {
        "All values": "not applicable: not running under WSL"
    }
    assert table_dict(markdown, "WSL resource limits") == {
        "All values": "not applicable: not running under WSL 2"
    }


def test_collect_report_with_nothing_installed_still_reports(kit):
    report = hw.collect_report(runner=kit.FakeRunner(), repo_root=kit.repo, environ={})
    assert report.exit_code == 1
    statuses = {finding.check: finding.status for finding in report.findings}
    assert statuses["gpu.name"] == "fail"
    assert statuses["docker"] == "fail"
    assert statuses["architecture"] == "warn"
    assert statuses["wsl2"] == "warn"
    assert statuses["host.ram"] == "warn"
    assert statuses["capacity.concurrency"] == "warn"
    assert statuses["collection"] == "warn"
    assert report.capacity.max_concurrent_trials is None
    assert not report.linux.available
    assert not report.gpu.available
    assert report.tools.python, "the interpreter can always describe itself"

    markdown = report.to_markdown()
    assert "None" not in markdown
    assert table_dict(markdown, "GPU") == {
        "All values": "unavailable: nvidia-smi: command not found"
    }
    assert table_dict(markdown, "Docker") == {
        "All values": "unavailable: docker: command not found"
    }
    assert table_dict(markdown, "Tools")["uv"] == "unavailable: uv: command not found"
    # The JSON says the same thing in data.
    data = json.loads(report.to_json())
    assert data["gpu"]["available"] is False
    assert data["gpu"]["reason"] == "nvidia-smi: command not found"
    assert data["gpu"]["gpus"] == []
    assert data["tools"]["harbor"] is None
    assert data["tools"]["unavailable"]["harbor"] == "harbor: command not found"


def test_collect_report_survives_a_bug_in_a_collector(kit, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(hw, "collect_gpu", broken)
    monkeypatch.setattr(hw, "collect_disks", broken)
    report = hw.collect_report(runner=kit.healthy(), repo_root=kit.repo, environ=kit.wsl_env)
    assert not report.gpu.available
    assert report.gpu.reason == "collector failed: RuntimeError: boom"
    assert report.disks.reason == "collector failed: RuntimeError: boom"
    assert report.docker.available, "the other collectors still ran"
    assert report.exit_code == 1
    (table,) = tables(sections(report.to_markdown())["Disks"])
    assert table[1] == ["All values"] + ["unavailable: collector failed: RuntimeError: boom"] * 2
    messages = {finding.check: finding.message for finding in report.findings}
    assert messages["disk.repository"] == (
        "Free space for the repository could not be measured: collector failed: RuntimeError: boom."
    )
    assert messages["collection"] == (
        "There are 2 values that could not be read and are marked unavailable below: disks, gpu."
    )


def test_io_test_runs_only_on_request(kit):
    seen: list[Path] = []

    def fake_io_test(directory: Path) -> hw.IoTestResult:
        seen.append(directory)
        return hw.IoTestResult(
            directory=str(directory),
            size_bytes=GIB,
            write_seconds=0.5,
            read_seconds=0.25,
            write_mb_per_s=2147.5,
            read_mb_per_s=4295.0,
            page_cache_dropped=True,
        )

    common = {"runner": kit.healthy(), "repo_root": kit.repo, "environ": kit.wsl_env}
    report = hw.collect_report(**common, io_test_runner=fake_io_test)
    assert report.io_test is None
    assert seen == []
    assert "Not run. Pass `--io-test`" in "\n".join(sections(report.to_markdown())["I/O test"])

    report = hw.collect_report(**common, io_test=True, io_test_runner=fake_io_test)
    assert seen == [Path(kit.repo) / ".scratch"]
    assert report.io_test is not None
    assert table_dict(report.to_markdown(), "I/O test") == {
        "Directory": f"`{kit.repo}/.scratch`",
        "File size": "1.00 GiB (1,073,741,824 bytes)",
        "Write, including fsync": "2147.5 MB/s",
        "Write time": "0.5 s",
        "Read": "4295 MB/s",
        "Read time": "0.25 s",
        "Page cache dropped before the read": "yes",
    }


def test_io_test_read_from_cache_is_labelled(kit):
    result = hw.IoTestResult(
        directory="/repo/.scratch",
        size_bytes=GIB,
        write_seconds=0.5,
        read_seconds=0.1,
        write_mb_per_s=2147.5,
        read_mb_per_s=10737.4,
        page_cache_dropped=False,
    )
    report = hw.collect_report(
        runner=kit.healthy(),
        repo_root=kit.repo,
        environ=kit.wsl_env,
        io_test=True,
        io_test_runner=lambda directory: result,
    )
    row = table_dict(report.to_markdown(), "I/O test")["Read"]
    assert row == "10737.4 MB/s (served from the page cache, so not a disk figure)"


def test_failed_io_test_is_reported_not_raised(kit):
    def exploding(directory: Path) -> hw.IoTestResult:
        raise PermissionError("denied")

    report = hw.collect_report(
        runner=kit.healthy(),
        repo_root=kit.repo,
        environ=kit.wsl_env,
        io_test=True,
        io_test_runner=exploding,
    )
    assert report.io_test is not None
    assert report.io_test.reason == "collector failed: PermissionError: denied"
    assert table_dict(report.to_markdown(), "I/O test") == {
        "All values": "unavailable: collector failed: PermissionError: denied"
    }


# --------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------


def test_json_round_trip(healthy_report):
    text = healthy_report.to_json()
    assert text.endswith("}\n")
    assert hw.HardwareReport.model_validate_json(text) == healthy_report

    data = json.loads(text)
    assert list(data) == [
        "schema_version",
        "generated_at",
        "collection_seconds",
        "repository_root",
        "expected",
        "findings",
        "capacity",
        "linux",
        "windows",
        "wsl_limits",
        "disks",
        "gpu",
        "docker",
        "tools",
        "io_test",
    ]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data["generated_at"]), "UTC, ISO 8601"
    assert data["linux"]["memory_total_bytes"] == 33363726336, "sizes are exact byte counts"
    assert data["gpu"]["gpus"][0]["memory_total_mib"] == 32607
    assert data["capacity"]["max_concurrent_trials"] == 5
    assert {finding["status"] for finding in data["findings"]} == {"ok", "warn"}
    assert data["wsl_limits"]["wslconfig"] is None
    assert data["wsl_limits"]["unavailable"]["wslconfig"].startswith("not applicable: ")


def test_json_rejects_unknown_fields(healthy_report):
    data = json.loads(healthy_report.to_json())
    data["linux"]["made_up"] = 1
    with pytest.raises(ValueError):
        hw.HardwareReport.model_validate(data)


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------


def test_markdown_has_findings_first_then_one_table_per_area(healthy_report):
    markdown = healthy_report.to_markdown()
    assert markdown.startswith("# Hardware and software environment\n")
    assert markdown.endswith("\n") and not markdown.endswith("\n\n")

    found = sections(markdown)
    assert list(found) == [
        "Findings",
        "Expected specification and capacity inputs",
        *AREA_HEADINGS,
        "I/O test",
        "How each area is read",
    ]
    for heading in ("Findings", *AREA_HEADINGS):
        assert len(tables(found[heading])) == 1, heading


def test_markdown_tables_are_well_formed(healthy_report):
    for heading, lines in sections(healthy_report.to_markdown()).items():
        for table in tables(lines):
            widths = {len(row) for row in table}
            assert len(widths) == 1, f"ragged table under {heading}"
            assert all(cell for row in table for cell in row), f"empty cell under {heading}"


def test_markdown_findings_are_ordered_by_severity(kit):
    runner = kit.healthy().remove_program("nvidia-smi")
    report = hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env)
    (table,) = tables(sections(report.to_markdown())["Findings"])
    assert table[0] == ["Status", "Check", "Finding"]
    statuses = [row[0] for row in table[1:]]
    assert statuses == sorted(statuses, key=["FAIL", "WARN", "ok"].index)
    assert statuses[0] == "FAIL"
    assert table[1][1] == "`gpu.name`"
    assert len(table) - 1 == len(report.findings)
    summary = "\n".join(sections(report.to_markdown())["Findings"])
    counts = (statuses.count("FAIL"), statuses.count("WARN"), statuses.count("ok"))
    assert f"{counts[0]} fail, {counts[1]} warn, {counts[2]} ok." in summary


def test_markdown_header_states_time_units_and_snapshot(kit):
    report = hw.collect_report(
        runner=kit.healthy(),
        repo_root=kit.repo,
        environ=kit.wsl_env,
        now=lambda: datetime(2026, 12, 5, 21, 30, 15, tzinfo=UTC),
        clock=iter([0.0, 4.24]).__next__,
    )
    head = report.to_markdown().split("## Findings")[0]
    assert (
        "Generated 2026-12-05 21:30:15 UTC by `python -m cascadebench.hardware` in 4.2 s, "
        f"for the repository at `{kit.repo}`." in head
    )
    assert "1 GiB is 2^30 bytes" in head
    assert "snapshot" in head


def test_markdown_linux_table(healthy_report):
    assert table_dict(healthy_report.to_markdown(), "Linux view") == {
        "Distribution": "Ubuntu 26.04 LTS",
        "Kernel": "`6.6.87.2-microsoft-standard-WSL2`",
        "Architecture": "`x86_64`",
        "WSL 2": "yes (kernel release 6.6.87.2-microsoft-standard-WSL2 is a Microsoft WSL 2 kernel)",
        "WSL distribution name": "Ubuntu",
        "CPU model": "Intel(R) Core(TM) Ultra 9 285K",
        "Logical CPUs": "24",
        "Memory total": "31.07 GiB (33,363,726,336 bytes)",
        "Memory available": "29.53 GiB",
        "Swap total": "8.00 GiB (8,589,934,592 bytes)",
        "Swap free": "8.00 GiB",
    }


def test_markdown_windows_table(healthy_report):
    assert table_dict(healthy_report.to_markdown(), "Windows host") == {
        "Edition": "Microsoft Windows 11 Home",
        "Version": "10.0.26300",
        "Build": "26300.10075",
        "Display version": "26H2",
        "OS architecture": "64-bit",
        "System": "Alienware Area-51 AAT2250",
        "CPU": "Intel(R) Core(TM) Ultra 9 285K",
        "CPU cores": "24",
        "Logical processors": "24",
        "Physical memory usable by Windows": "63.46 GiB (68,135,153,664 bytes)",
        "Physical memory installed": (
            "64.00 GiB (68,719,476,736 bytes): 2 x 32.00 GiB DDR5 at 6400 MT/s"
        ),
        "Physical disk 0": "PC811 SK hynix 2048GB: SSD, NVMe, 1907.73 GiB (2048.41 GB decimal)",
        "System drive": "C:",
        "System drive filesystem": "NTFS",
        "System drive size": "1881.28 GiB (2,020,010,356,736 bytes)",
        "System drive free": "720.68 GiB (773,828,182,016 bytes)",
        "Page file size": "4.00 GiB (system managed)",
        "Page file path": "`C:\\pagefile.sys`",
        "Sleep after, on AC power": "never",
        "Hibernate after, on AC power": "never",
        "WSL version": "2.5.9.0",
        "Kernel version reported by wsl.exe": "6.6.87.2-1",
    }


def test_markdown_wsl_limits_table(healthy_report):
    assert table_dict(healthy_report.to_markdown(), "WSL resource limits") == {
        ".wslconfig path": "`C:\\Users\\user\\.wslconfig`",
        ".wslconfig": "does not exist",
        "Limits come from": "WSL defaults (no .wslconfig)",
        "Configured memory": "not set (no .wslconfig)",
        "Configured processors": "not set (no .wslconfig)",
        "Configured swap": "not set (no .wslconfig)",
        "Memory seen in the VM": (
            "31.07 GiB (33,363,726,336 bytes), 49.0% of the 63.46 GiB usable by Windows"
        ),
        "Processors seen in the VM": "24 (host has 24)",
        "Swap seen in the VM": "8.00 GiB (8,589,934,592 bytes)",
    }


def test_markdown_wsl_limits_table_with_a_config(kit, synthetic):
    value = {
        "path": "C:\\Users\\user\\.wslconfig",
        "exists": True,
        "content": synthetic("wslconfig_with_limits.ini").replace("swap=0\n", ""),
    }
    runner = kit.healthy().set(
        hw.WSLCONFIG_COMMAND, kit.ok(json.dumps({"wslconfig": {"ok": True, "value": value}}))
    )
    report = hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env)
    table = table_dict(report.to_markdown(), "WSL resource limits")
    assert table[".wslconfig"] == "exists"
    assert (
        table["Limits come from"] == ".wslconfig sets memory, processors; WSL defaults for the rest"
    )
    assert table["Configured memory"] == "48GB (48.00 GiB (51,539,607,552 bytes))"
    assert table["Configured processors"] == "16"
    assert table["Configured swap"] == "not set"


def test_markdown_disks_table(healthy_report):
    (table,) = tables(sections(healthy_report.to_markdown())["Disks"])
    assert table == [
        ["Item", "Repository root", "Docker data root"],
        ["Path", "`/home/user/projects/CascadeBench`", "`/var/lib/docker`"],
        ["Measured in", "this Linux system", "WSL distribution docker-desktop (Docker Desktop VM)"],
        ["Device", "`/dev/sdd`", "`/dev/sde`"],
        ["Filesystem type", "ext4", "ext4"],
        ["Size", "1006.9 GiB", "1006.9 GiB"],
        ["Used", "43.9 GiB", "20.8 GiB"],
        ["Free for non-root users", "911.8 GiB", "934.8 GiB"],
        ["Mount point", "`/`", "`/tmp/docker-desktop-root/var/lib`"],
        [
            "Windows file backing it",
            "`C:\\Users\\user\\AppData\\Local\\wsl\\{00000000-0000-0000-0000-000000000000}\\ext4.vhdx`",
            "`C:\\Users\\user\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx`",
        ],
        ["Current size of that file", "45.2 GiB", "23.0 GiB"],
        ["Windows drive holding it", "C:", "C:"],
        ["Free on that Windows drive", "720.7 GiB", "720.7 GiB"],
    ]


def test_markdown_gpu_docker_and_tools_tables(healthy_report):
    markdown = healthy_report.to_markdown()
    assert table_dict(markdown, "GPU") == {
        "GPU 0 name": "NVIDIA GeForce RTX 5090",
        "GPU 0 driver version": "621.24",
        "GPU 0 VRAM total": "32607 MiB (31.84 GiB)",
        "GPU 0 VRAM used": "1961 MiB",
        "GPU 0 temperature": "38.9 \u00b0C",
        "GPU 0 utilisation": "0 %",
        "nvidia-smi version": "620.73.02",
        "NVML version": "620.73",
        "CUDA version reported by nvidia-smi": "13.5",
    }
    assert table_dict(markdown, "Docker") == {
        "Client version": "29.9.2",
        "Server version": "29.9.2",
        "Platform": "Docker Desktop 4.97.0 (244584)",
        "Operating system": "Docker Desktop",
        "Kernel": "`6.6.87.2-microsoft-standard-WSL2`",
        "Architecture": "`x86_64`",
        "CPUs": "24",
        "Memory": "31.07 GiB (33,363,726,336 bytes)",
        "Storage driver": "overlayfs",
        "Runtimes": "io.containerd.runc.v2, nvidia, runc",
        "Default runtime": "runc",
        "Cgroup version": "2",
        "Data root": "`/var/lib/docker`",
        "Compose version": "v5.6.1",
        "buildx version": "v0.38.1",
        "Images": "6",
        "Containers": "1 (1 running, 0 paused, 0 stopped)",
    }
    tools = table_dict(markdown, "Tools")
    assert tools["uv"] == "0.13.13"
    assert tools["Harbor"] == "0.28.0"
    assert tools["git"] == "2.53.0"
    assert tools["Python"].startswith("CPython 3.13")


def test_markdown_expected_table_shows_the_inputs_and_the_bound(healthy_report):
    assert table_dict(
        healthy_report.to_markdown(), "Expected specification and capacity inputs"
    ) == {
        "Expected GPU": "name contains 'RTX 5090'",
        "Expected minimum VRAM": "32 GiB",
        "Expected minimum host RAM": "64 GiB",
        "Expected architecture": "x86_64",
        "Expected Linux distribution": "os-release ID is 'ubuntu'",
        "WSL 2 required": "yes",
        "Docker required": "yes",
        "Expected Docker platform": "name contains 'Docker Desktop'",
        "Tolerance on nominal capacities": "3%",
        "Memory headroom kept free": "8 GiB",
        "Memory limit per trial": "4 GiB",
        "Upper bound on concurrent trials (memory only)": (
            "5 = floor((31.07 GiB - 8 GiB) / 4 GiB), memory from Docker daemon and Linux MemTotal"
        ),
    }


def test_markdown_partial_gaps_say_unavailable_with_the_reason(kit, synthetic):
    runner = kit.healthy()
    runner.remove(hw.HARBOR_VERSION)
    runner.set(hw.NVIDIA_SMI_QUERY, kit.ok(synthetic("nvidia_smi_query_two_gpus.csv")))
    runner.set(hw.CAT_MEMINFO, kit.timed_out)
    report = hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env)
    markdown = report.to_markdown()

    assert table_dict(markdown, "Tools")["Harbor"] == "unavailable: harbor: command not found"
    gpu = table_dict(markdown, "GPU")
    assert gpu["GPU 0 temperature"] == "41 \u00b0C"
    assert gpu["GPU 1 temperature"] == "unavailable: nvidia-smi reported [N/A]"
    assert gpu["GPU 1 utilisation"] == "unavailable: nvidia-smi reported [Not Supported]"
    linux = table_dict(markdown, "Linux view")
    assert linux["Memory total"] == "unavailable: cat timed out after 20 s"
    assert linux["Kernel"] == "`6.6.87.2-microsoft-standard-WSL2`"
    limits = table_dict(markdown, "WSL resource limits")
    assert limits["Memory seen in the VM"] == "unavailable: cat timed out after 20 s"
    assert "None" not in markdown


def test_markdown_escapes_awkward_text_in_cells(kit):
    runner = kit.healthy().set(
        hw.GIT_VERSION, kit.failed(1, stderr="fatal: bad | pipe in C:\\path\\x and <tag>\n")
    )
    report = hw.collect_report(runner=runner, repo_root=kit.repo, environ=kit.wsl_env)
    markdown = report.to_markdown()
    line = next(line for line in markdown.splitlines() if line.startswith("| git |"))
    assert line == (
        "| git | unavailable: git exited with status 1: fatal: bad \\| pipe in "
        "C:\\\\path\\\\x and \\<tag> |"
    )
    assert len(cells(line)) == 2


def test_code_cells_keep_backslashes_and_survive_backticks_and_pipes():
    assert hw._cell_text(hw._Code("C:\\Users\\user\\.wslconfig")) == "`C:\\Users\\user\\.wslconfig`"
    assert hw._cell_text(hw._Code("a|b")) == "`a\\|b`"
    assert hw._cell_text(hw._Code("odd`name")) == "``odd`name``"
    assert hw._cell_text(hw._Code("`edge`")) == "`` `edge` ``"
    assert hw._cell_text("two\nlines   here") == "two lines here"


def test_markdown_sources_table_names_every_area(healthy_report):
    (table,) = tables(sections(healthy_report.to_markdown())["How each area is read"])
    assert [row[0] for row in table[1:]] == AREA_HEADINGS
    assert "never written" in dict(table[1:])["WSL resource limits"]
    assert "wslpath" in dict(table[1:])["Linux view"]


# --------------------------------------------------------------------------
# Whatever the tools print, there is a report
# --------------------------------------------------------------------------

GARBAGE = [
    "",
    "\n",
    "{",
    "{}",
    "[]",
    "null",
    '{"os": null, "cpu": {"ok": true, "value": "text"}}',
    '{"ServerVersion": "29.9.2"}',
    '{"wslconfig": {"ok": true, "value": {"exists": true, "path": null, "content": "[wsl2]\\n'
    'processors=²\\nmemory=1.5.5GB\\nswap=-1"}}}',
    "Filesystem Type 1024-blocks Used Available Capacity Mounted on\n",
    "Filesystem Type 1024-blocks Used Available Capacity Mounted on\n/dev/sdd ext4 1 2 3 4% /\n",
    "², NVIDIA GeForce RTX 5090, 621.24, 32607, 1961, 38.90, 0\n",
    "0, NVIDIA GeForce RTX 5090, 621.24, [N/A], [N/A], [N/A], [N/A]\n",
    '0, "a, b", 621.24, -5, 1e9, nan, inf\n',
    "WSL version: ²\n",
    "\\\\wsl.localhost\\\n",
    "4.4.0-19041-Microsoft\n",
    "6.14.0-37-generic\n",
    "aarch64\n",
    "\x00\x01� binary ﻿ junk | with <pipes> and `ticks`\n",
    "x" * 5000,
]

SPECS = [
    hw.ExpectedSpec(),
    hw.ExpectedSpec(gpu_name_contains="", min_vram_gib=0, min_host_ram_gib=0),
    hw.ExpectedSpec(require_wsl2=False, require_docker=False, distribution_id=""),
    hw.ExpectedSpec(docker_platform_contains="", nominal_tolerance=0),
    hw.ExpectedSpec(memory_headroom_gib=0, per_trial_memory_gib=1 / GIB),
    hw.ExpectedSpec(memory_headroom_gib=float(GIB), per_trial_memory_gib=float(GIB)),
    hw.ExpectedSpec(min_vram_gib=float(GIB), min_host_ram_gib=float(GIB), architecture=""),
]


def test_a_report_comes_out_whatever_the_tools_print(kit):
    """Random damage to the tools' output: no collector raises and the exit status is right.

    Each round breaks up to six commands of the healthy machine (missing, timing
    out, failing, empty, cut short, or printing something else) and then needs a
    report that renders, survives a JSON round trip, and exits 1 exactly when a
    finding is ``fail``. A collector that raised would show as "collector failed".
    """
    rng = random.Random(20261205)
    environments = [kit.wsl_env, {}, {"WSL_INTEROP": "/run/WSL/1_interop"}]
    for round_number in range(400):
        runner = kit.healthy()
        broken = rng.sample(sorted(runner.responses), rng.randint(0, 6))
        for command in broken:
            original = runner.responses[command].stdout
            damage = rng.choice(["missing", "timeout", "failed", "empty", "cut", "garbage"])
            if damage == "missing":
                runner.remove(command)
            elif damage == "timeout":
                runner.set(command, kit.timed_out)
            elif damage == "failed":
                runner.set(command, kit.failed(rng.randint(1, 255), stderr=rng.choice(GARBAGE)))
            elif damage == "empty":
                runner.set(command, kit.ok(""))
            elif damage == "cut":
                runner.set(command, kit.ok(original[: rng.randint(0, len(original))]))
            else:
                runner.set(command, kit.ok(rng.choice(GARBAGE)))
        spec, environ = rng.choice(SPECS), rng.choice(environments)
        context = f"round {round_number}: {[command[:2] for command in broken]}"

        report = hw.collect_report(
            runner=runner, repo_root=kit.repo, expected=spec, environ=environ
        )

        areas = [
            report.linux,
            report.windows,
            report.wsl_limits,
            report.disks,
            report.disks.repository,
            report.disks.docker_data_root,
            report.gpu,
            report.docker,
            report.tools,
        ]
        for area in areas:
            assert not (area.reason or "").startswith("collector failed"), (
                f"{context}: {type(area).__name__}: {area.reason}"
            )
        statuses = [finding.status for finding in report.findings]
        assert report.exit_code == (1 if "fail" in statuses else 0), context
        assert len({finding.check for finding in report.findings}) == len(statuses), context
        markdown = report.to_markdown()
        for heading, lines in sections(markdown).items():
            for table in tables(lines):
                assert len({len(row) for row in table}) == 1, f"{context}: ragged {heading}"
        assert hw.HardwareReport.model_validate_json(report.to_json()) == report, context


# --------------------------------------------------------------------------
# The real machine
# --------------------------------------------------------------------------


@pytest.mark.slow
def test_live_collection_holds_together_on_this_machine():
    """Runs the real, read-only commands on whatever machine the tests are on.

    Nothing is asserted about the values, only that no collector trips over what
    the real tools print and that the report can be exported. Tools that are not
    installed simply show up as unavailable. The I/O test is not run.
    """
    report = hw.collect_report(repo_root=Path(__file__).resolve().parents[2], timeout=15)

    for name in ("linux", "windows", "wsl_limits", "disks", "gpu", "docker", "tools"):
        reason = getattr(report, name).reason or ""
        assert not reason.startswith("collector failed"), f"{name}: {reason}"
    assert report.io_test is None
    assert report.tools.python
    assert report.generated_at.utcoffset() == timedelta(0)
    assert hw.HardwareReport.model_validate_json(report.to_json()) == report
    markdown = report.to_markdown()
    assert "None" not in markdown
    for heading, lines in sections(markdown).items():
        for table in tables(lines):
            assert len({len(row) for row in table}) == 1, f"ragged table under {heading}"

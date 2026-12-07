"""Collectors of cascadebench.hardware, driven by a fake command runner.

Each collector is exercised on the captured "healthy workstation" answers and on
the ways a tool can let it down: not installed, timing out, exiting non-zero,
printing garbage. In every case the collector must return a model whose missing
values say ``unavailable`` with the reason, and must not raise.
"""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cascadebench import hardware as hw

GIB = 1 << 30
POWERSHELL_FALLBACK = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
WSL_FALLBACK = "/mnt/c/Windows/System32/wsl.exe"


def value_fields(model) -> set[str]:
    return set(model.model_fields) - {"available", "reason", "unavailable"}


# --------------------------------------------------------------------------
# run_command (real, tiny subprocesses) and the runner plumbing
# --------------------------------------------------------------------------


def test_run_command_captures_output_and_status():
    result = hw.run_command([sys.executable, "-c", "print('hello'); raise SystemExit(0)"], 30)
    assert result.ok
    assert (result.returncode, result.stdout, result.error) == (0, "hello\n", None)


def test_run_command_decodes_utf16_and_carriage_returns():
    code = "import sys; sys.stdout.buffer.write('WSL version: 2.5.9.0\\r\\n'.encode('utf-16-le'))"
    result = hw.run_command([sys.executable, "-c", code], 30)
    assert result.stdout == "WSL version: 2.5.9.0\n"


def test_run_command_reports_a_non_zero_exit():
    code = "import sys; sys.stderr.write('boom: it broke\\nsecond line\\n'); sys.exit(3)"
    result = hw.run_command([sys.executable, "-c", code], 30)
    assert not result.ok
    assert result.returncode == 3
    assert result.failure() == f"{sys.executable} exited with status 3: boom: it broke"


def test_failure_text_prefers_stderr_and_never_quotes_json():
    def result(stdout: str = "", stderr: str = "") -> hw.CommandResult:
        return hw.CommandResult(argv=("tool",), returncode=2, stdout=stdout, stderr=stderr)

    assert result(stdout="out line\n", stderr="\nerr line\nmore\n").failure() == (
        "tool exited with status 2: err line"
    )
    assert result(stdout="only stdout\n").failure() == "tool exited with status 2: only stdout"
    assert result(stdout='{"Client": {}}\n').failure() == "tool exited with status 2"
    assert result().failure() == "tool exited with status 2"
    assert result(stderr="x" * 1000).failure() == "tool exited with status 2: " + "x" * 300


def test_failure_text_reads_powershell_clixml(captured):
    def result(stdout: str = "", stderr: str = "") -> hw.CommandResult:
        return hw.CommandResult(
            argv=("powershell.exe",), returncode=1, stdout=stdout, stderr=stderr
        )

    assert result(stderr=captured("powershell_error.clixml.txt")).failure() == (
        "powershell.exe exited with status 1: Get-CimInstance : Invalid class"
    )
    progress_only = '#< CLIXML\n<Objs><Obj S="progress"><MS><PR N="Record" /></MS></Obj></Objs>'
    assert result(stdout="partial\n", stderr=progress_only).failure() == (
        "powershell.exe exited with status 1: partial"
    )
    assert result(stderr=progress_only).failure() == "powershell.exe exited with status 1"


def test_run_command_missing_program_does_not_raise():
    result = hw.run_command(["cascadebench-no-such-program", "--version"], 5)
    assert not result.ok
    assert result.missing
    assert result.returncode is None
    assert result.failure() == "cascadebench-no-such-program: command not found"


def test_run_command_applies_the_timeout():
    result = hw.run_command([sys.executable, "-c", "import time; time.sleep(30)"], 0.3)
    assert not result.ok
    assert not result.missing
    assert result.failure() == f"{sys.executable} timed out after 0.3 s"


def test_run_command_unstartable_program_does_not_raise(tmp_path):
    script = tmp_path / "not-executable"
    script.write_text("#!/bin/sh\necho hi\n")
    result = hw.run_command([str(script)], 5)
    assert not result.ok
    assert "could not be started" in result.failure()


def test_run_command_empty_command():
    assert hw.run_command([], 5).failure() == "empty command"


def test_the_module_starts_processes_in_one_place_and_with_a_timeout():
    """A guard: run_command stays the only way out, and it always passes a timeout."""
    tree = ast.parse(Path(hw.__file__).read_text(encoding="utf-8"))
    attributes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
    ]
    used = {f"{node.value.id}.{node.attr}" for node in attributes}
    assert {name for name in used if name.startswith("subprocess.")} == {
        "subprocess.run",
        "subprocess.DEVNULL",
        "subprocess.TimeoutExpired",
    }
    assert not {
        name for name in used if name.startswith(("os.system", "os.popen", "os.spawn", "os.exec"))
    }
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and (node.func.value.id, node.func.attr) == ("subprocess", "run")
    ]
    assert len(calls) == 1
    keywords = {keyword.arg for keyword in calls[0].keywords}
    assert {"timeout", "stdin", "capture_output"} <= keywords
    assert "shell" not in keywords


def test_run_command_gives_children_no_stdin_and_a_plain_locale():
    code = (
        "import os, sys; "
        "print(os.environ['LC_ALL'], os.environ['HARBOR_TELEMETRY'], repr(sys.stdin.read()))"
    )
    result = hw.run_command([sys.executable, "-c", code], 30)
    assert result.stdout == "C 0 ''\n"


def test_run_command_does_not_use_a_shell():
    result = hw.run_command(
        [sys.executable, "-c", "import sys; print(sys.argv[1])", "$HOME;ls"], 30
    )
    assert result.stdout == "$HOME;ls\n"


def test_windows_tools_are_retried_at_their_usual_path(kit):
    runner = kit.FakeRunner({(WSL_FALLBACK, "--version"): kit.ok("WSL version: 2.5.9.0\n")})
    result = hw._run(runner, hw.WSL_VERSION, 5)
    assert result.ok
    assert runner.commands == [hw.WSL_VERSION, (WSL_FALLBACK, "--version")]


def test_a_missing_linux_tool_is_not_retried(kit):
    runner = kit.FakeRunner()
    result = hw._run(runner, hw.GIT_VERSION, 5)
    assert result.missing
    assert runner.commands == [hw.GIT_VERSION]


def test_a_tool_that_exists_but_fails_is_not_retried_elsewhere(kit):
    runner = kit.FakeRunner(
        {
            hw.WSL_VERSION: kit.failed(1, stderr="broken\n"),
            (WSL_FALLBACK, "--version"): kit.ok("WSL version: 9.9.9.9\n"),
        }
    )
    result = hw._run(runner, hw.WSL_VERSION, 5)
    assert result.failure() == "wsl.exe exited with status 1: broken"
    assert runner.commands == [hw.WSL_VERSION]


def test_nvidia_smi_is_found_where_wsl_mounts_it(kit, captured):
    """Under a minimal PATH, /usr/lib/wsl/lib is not searched; the collector looks there."""
    mounted = "/usr/lib/wsl/lib/nvidia-smi"
    runner = kit.FakeRunner(
        {
            (mounted, *hw.NVIDIA_SMI_QUERY[1:]): kit.ok(captured("nvidia_smi_query.csv")),
            (mounted, "--version"): kit.ok(captured("nvidia_smi_version.txt")),
        }
    )
    gpu = hw.collect_gpu(runner)
    assert gpu.available
    assert gpu.gpus[0].name == "NVIDIA GeForce RTX 5090"
    assert gpu.nvidia_smi_version == "620.73.02"


def test_uv_is_found_where_its_installer_puts_it(kit, captured, tmp_path, monkeypatch):
    """Regression: from a shell that is not a login shell, uv was "command not found".

    uv's installer uses ~/.local/bin, which only login shells put on PATH, so the
    version of an installed uv was reported as unavailable.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    installed = str(tmp_path / ".local" / "bin" / "uv")
    runner = (
        kit.healthy()
        .remove(hw.UV_VERSION)
        .set((installed, "--version"), kit.ok(captured("uv_version.txt")))
    )
    tools = hw.collect_tools(runner)
    assert tools.uv == "0.13.13"
    assert tools.unavailable == {}
    assert runner.commands[:2] == [hw.UV_VERSION, (installed, "--version")]


def test_uv_missing_everywhere_is_still_command_not_found(kit, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tools = hw.collect_tools(kit.healthy().remove(hw.UV_VERSION))
    assert tools.unavailable == {"uv": "uv: command not found"}


def test_fallback_path_without_a_home_directory(monkeypatch):
    def no_home(self):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(hw.Path, "expanduser", no_home)
    assert hw._fallback_path("uv") is None
    assert hw._fallback_path("wsl.exe") == WSL_FALLBACK, "absolute locations need no home"
    assert hw._fallback_path("git") is None


def test_a_runner_that_raises_becomes_a_failed_result():
    def exploding(argv, timeout):
        raise RuntimeError("runner bug")

    result = hw._run(exploding, hw.GIT_VERSION, 5)
    assert not result.ok
    assert result.failure() == "git could not be run: RuntimeError: runner bug"


def test_powershell_command_encodes_the_script_as_utf16_base64():
    import base64

    command = hw.powershell_command("Write-Output 'h\u00e9llo'")
    assert command[:5] == (
        "powershell.exe",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
    )
    assert base64.b64decode(command[5]).decode("utf-16-le") == "Write-Output 'h\u00e9llo'"


@pytest.mark.parametrize(
    "script", [hw.WINDOWS_HOST_SCRIPT, hw.WSLCONFIG_SCRIPT, hw.VIRTUAL_DISKS_SCRIPT]
)
def test_powershell_probes_only_read(script):
    """A guard against a probe ever growing a command that changes the host."""
    lowered = script.lower()
    for verb in (
        "set-",
        "new-item",
        "remove-",
        "out-file",
        "add-content",
        "clear-",
        "move-",
        "copy-",
        "rename-",
        "start-",
        "stop-",
        "restart-",
        "invoke-webrequest",
        "/change",
        "/set",
        "/h ",
        "writealltext",
        "> ",
    ):
        assert verb not in lowered, verb


# --------------------------------------------------------------------------
# Linux view
# --------------------------------------------------------------------------


def test_collect_linux_healthy(kit):
    runner = kit.healthy()
    info = hw.collect_linux(runner, timeout=7, environ=kit.wsl_env)
    assert info.available
    assert info.unavailable == {}
    assert info.distribution == "Ubuntu 26.04 LTS"
    assert (info.distribution_id, info.distribution_version) == ("ubuntu", "26.04")
    assert info.kernel == "6.6.87.2-microsoft-standard-WSL2"
    assert info.architecture == "x86_64"
    assert (info.is_wsl, info.is_wsl2) == (True, True)
    assert info.wsl_distro_name == "Ubuntu"
    assert info.cpu_model == "Intel(R) Core(TM) Ultra 9 285K"
    assert info.logical_cpus == 24
    assert info.memory_total_bytes == 33363726336
    assert info.memory_available_bytes == 30959628 * 1024
    assert (info.swap_total_bytes, info.swap_free_bytes) == (8 * GIB, 8 * GIB)
    assert {timeout for _, timeout in runner.calls} == {7}, "every subprocess gets the timeout"


def test_collect_linux_nothing_installed(kit):
    info = hw.collect_linux(kit.FakeRunner(), environ={})
    assert not info.available
    assert info.reason == "no Linux system information could be read: uname: command not found"
    assert set(info.unavailable) == value_fields(hw.LinuxInfo)
    assert set(info.unavailable.values()) == {info.reason}
    assert info.is_wsl2 is None


def test_collect_linux_partial_failures_keep_their_own_reasons(kit):
    runner = kit.healthy()
    runner.set(hw.CAT_MEMINFO, kit.timed_out)
    runner.set(
        hw.CAT_OS_RELEASE, kit.failed(1, stderr="cat: /etc/os-release: No such file or directory\n")
    )
    runner.set(hw.CAT_CPUINFO, kit.ok("garbage that is not cpuinfo\n"))
    runner.set(hw.UNAME_MACHINE, kit.ok("\n"))
    info = hw.collect_linux(runner, timeout=20, environ=kit.wsl_env)

    assert info.available
    assert info.kernel == "6.6.87.2-microsoft-standard-WSL2"
    assert info.is_wsl2 is True
    assert info.memory_total_bytes is None
    assert info.unavailable["memory_total_bytes"] == "cat timed out after 20 s"
    assert info.unavailable["swap_total_bytes"] == "cat timed out after 20 s"
    assert info.unavailable["distribution"] == (
        "cat exited with status 1: cat: /etc/os-release: No such file or directory"
    )
    assert info.unavailable["cpu_model"] == "/proc/cpuinfo has no 'model name' field"
    assert info.unavailable["logical_cpus"] == "/proc/cpuinfo lists no 'processor' entries"
    assert info.unavailable["architecture"] == "uname printed nothing"


def test_collect_linux_meminfo_without_expected_lines(kit):
    runner = kit.healthy().set(hw.CAT_MEMINFO, kit.ok("MemTotal:       32581764 kB\n"))
    info = hw.collect_linux(runner, environ=kit.wsl_env)
    assert info.memory_total_bytes == 33363726336
    assert info.unavailable["memory_available_bytes"] == "/proc/meminfo has no MemAvailable line"
    assert info.unavailable["swap_total_bytes"] == "/proc/meminfo has no SwapTotal line"


def test_collect_linux_on_bare_metal(kit, synthetic):
    runner = kit.healthy()
    runner.set(hw.UNAME_RELEASE, kit.ok("6.14.0-37-generic\n"))
    runner.set(hw.UNAME_MACHINE, kit.ok("aarch64\n"))
    runner.set(hw.CAT_CPUINFO, kit.ok(synthetic("proc_cpuinfo_aarch64.txt")))
    info = hw.collect_linux(runner, environ={})
    assert (info.is_wsl, info.is_wsl2) == (False, False)
    assert info.architecture == "aarch64"
    assert info.logical_cpus == 2
    assert info.unavailable == {
        "wsl_distro_name": "not applicable: not running under WSL",
        "cpu_model": "/proc/cpuinfo has no 'model name' field",
    }


def test_collect_linux_reads_the_environment_it_is_given(kit, monkeypatch):
    monkeypatch.setenv("WSL_DISTRO_NAME", "FromRealEnvironment")
    assert hw.collect_linux(kit.healthy()).wsl_distro_name == "FromRealEnvironment"
    assert (
        hw.collect_linux(kit.healthy(), environ={"WSL_DISTRO_NAME": "Given"}).wsl_distro_name
        == "Given"
    )


def test_collect_linux_asks_wslpath_when_the_distribution_variable_is_missing(kit):
    """Regression: without WSL_DISTRO_NAME (cron, a service, env -i) the name was unavailable.

    The name is what links the repository's filesystem to its virtual disk on
    Windows, so that information was lost with it.
    """
    runner = kit.healthy()  # answers wslpath with the captured \\wsl.localhost\Ubuntu\
    info = hw.collect_linux(runner, timeout=7, environ={})
    assert info.is_wsl2 is True, "the kernel release alone identifies WSL 2"
    assert info.wsl_distro_name == "Ubuntu"
    assert info.unavailable == {}
    assert (hw.WSLPATH_ROOT, 7) in runner.calls, "asked once, with the timeout"
    assert runner.commands.count(hw.WSLPATH_ROOT) == 1


def test_collect_linux_does_not_ask_wslpath_when_the_variable_is_set(kit):
    runner = kit.healthy().set(hw.WSLPATH_ROOT, kit.ok("\\\\wsl.localhost\\Other\\\n"))
    info = hw.collect_linux(runner, environ=kit.wsl_env)
    assert info.wsl_distro_name == "Ubuntu"
    assert hw.WSLPATH_ROOT not in runner.commands


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (None, "WSL_DISTRO_NAME is not set and wslpath: command not found"),
        ("timed_out", "WSL_DISTRO_NAME is not set and wslpath timed out after 20 s"),
        (
            ("failed", 1, "wslpath: /: Invalid argument\n"),
            "WSL_DISTRO_NAME is not set and wslpath exited with status 1: "
            "wslpath: /: Invalid argument",
        ),
        (
            ("ok", "C:\\somewhere\n"),
            "WSL_DISTRO_NAME is not set and wslpath -w / printed C:\\somewhere",
        ),
        (("ok", "\n"), "WSL_DISTRO_NAME is not set and wslpath -w / printed nothing"),
    ],
)
def test_collect_linux_distribution_name_unavailable_says_why(kit, response, reason):
    runner = kit.healthy()
    if response is None:
        runner.remove(hw.WSLPATH_ROOT)
    elif response == "timed_out":
        runner.set(hw.WSLPATH_ROOT, kit.timed_out)
    elif response[0] == "failed":
        runner.set(hw.WSLPATH_ROOT, kit.failed(response[1], stderr=response[2]))
    else:
        runner.set(hw.WSLPATH_ROOT, kit.ok(response[1]))
    info = hw.collect_linux(runner, environ={})
    assert info.wsl_distro_name is None
    assert info.unavailable == {"wsl_distro_name": reason}


def test_collect_linux_never_asks_wslpath_outside_wsl(kit):
    runner = kit.healthy().set(hw.UNAME_RELEASE, kit.ok("6.14.0-37-generic\n"))
    info = hw.collect_linux(runner, environ={})
    assert info.is_wsl is False
    assert info.unavailable["wsl_distro_name"] == "not applicable: not running under WSL"
    assert hw.WSLPATH_ROOT not in runner.commands


def test_the_repository_backing_is_found_without_the_distribution_variable(kit):
    """End to end: the report on a WSL 2 system whose environment was stripped."""
    runner = kit.healthy()
    report = hw.collect_report(runner=runner, repo_root=kit.repo, environ={})
    repository = report.disks.repository
    assert repository.host_file is not None and repository.host_file.endswith("\\ext4.vhdx")
    assert repository.host_drive == "C:"
    assert repository.unavailable == {}
    statuses = {finding.check: finding.status for finding in report.findings}
    assert statuses["collection"] == "ok"


# --------------------------------------------------------------------------
# Windows host
# --------------------------------------------------------------------------


def test_collect_windows_host_healthy(kit):
    runner = kit.healthy()
    host = hw.collect_windows_host(runner, timeout=10)
    assert host.available
    assert host.unavailable == {}
    assert host.edition == "Microsoft Windows 11 Home"
    assert host.build == "26300"
    assert host.cpu_name == "Intel(R) Core(TM) Ultra 9 285K"
    assert host.memory_usable_bytes == 68135153664
    assert host.memory_installed_bytes == 64 * GIB
    assert host.system_drive_size_bytes == 2020010356736
    assert host.pagefile_allocated_bytes == 4 * GIB
    assert (host.sleep_ac_timeout_s, host.hibernate_ac_timeout_s) == (0, 0)
    assert (host.wsl_version, host.wsl_kernel_version) == ("2.5.9.0", "6.6.87.2-1")
    assert runner.calls == [(hw.WINDOWS_HOST_COMMAND, 30), (hw.WSL_VERSION, 10)], (
        "the WMI probe gets three timeouts, and wslinfo is not needed"
    )


def test_collect_windows_host_without_interop(kit):
    runner = kit.FakeRunner()
    host = hw.collect_windows_host(runner)
    assert not host.available
    assert host.reason == "Windows host probe failed: powershell.exe: command not found"
    assert set(host.unavailable) == value_fields(hw.WindowsHostInfo)
    assert (POWERSHELL_FALLBACK, *hw.WINDOWS_HOST_COMMAND[1:]) in runner.commands
    assert (WSL_FALLBACK, "--version") in runner.commands


def test_collect_windows_host_finds_powershell_off_the_path(kit, captured):
    runner = kit.FakeRunner(
        {
            (POWERSHELL_FALLBACK, *hw.WINDOWS_HOST_COMMAND[1:]): kit.ok(
                captured("windows_host.json")
            ),
            (WSL_FALLBACK, "--version"): kit.ok(captured("wsl_version.utf16le.bin")),
        }
    )
    host = hw.collect_windows_host(runner)
    assert host.available
    assert host.edition == "Microsoft Windows 11 Home"
    assert host.wsl_version == "2.5.9.0"


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ("timed_out", "Windows host probe failed: powershell.exe timed out after 60 s"),
        (
            ("failed", 1, "", "Get-CimInstance : Access denied\n"),
            "Windows host probe failed: powershell.exe exited with status 1: "
            "Get-CimInstance : Access denied",
        ),
        (
            ("ok", "this is not json\n"),
            "Windows host probe failed: powershell.exe output could not be parsed: "
            "no JSON object in the output",
        ),
        (
            ("ok", '{"os": {"ok": true, "value": '),
            "Windows host probe failed: powershell.exe output could not be parsed: "
            "no JSON object in the output",
        ),
    ],
)
def test_collect_windows_host_probe_failures_keep_the_wsl_version(kit, response, reason):
    runner = kit.healthy()
    if response == "timed_out":
        runner.set(hw.WINDOWS_HOST_COMMAND, kit.timed_out)
    elif response[0] == "failed":
        runner.set(hw.WINDOWS_HOST_COMMAND, kit.failed(response[1], response[2], response[3]))
    else:
        runner.set(hw.WINDOWS_HOST_COMMAND, kit.ok(response[1]))
    host = hw.collect_windows_host(runner)

    assert host.available, "the WSL version was still read"
    assert host.wsl_version == "2.5.9.0"
    assert host.edition is None
    assert host.memory_usable_bytes is None
    assert host.memory_modules == []
    missing = value_fields(hw.WindowsHostInfo) - {"wsl_version", "wsl_kernel_version"}
    assert set(host.unavailable) == missing
    assert set(host.unavailable.values()) == {reason}


def test_collect_windows_host_reports_a_powershell_error_in_plain_words(kit, captured):
    runner = kit.healthy().set(
        hw.WINDOWS_HOST_COMMAND, kit.failed(1, stderr=captured("powershell_error.clixml.txt"))
    )
    host = hw.collect_windows_host(runner)
    assert host.unavailable["edition"] == (
        "Windows host probe failed: powershell.exe exited with status 1: "
        "Get-CimInstance : Invalid class"
    )


def test_collect_windows_host_wsl_version_falls_back_to_wslinfo(kit):
    runner = kit.healthy().set(
        hw.WSL_VERSION, kit.failed(1, stdout="Invalid command line option: --version\n")
    )
    host = hw.collect_windows_host(runner)
    assert host.wsl_version == "2.5.9.0"
    assert host.wsl_kernel_version is None
    assert host.unavailable == {
        "wsl_kernel_version": "only wsl.exe --version reports it: wsl.exe exited with status 1: "
        "Invalid command line option: --version"
    }
    assert runner.commands[-1] == hw.WSLINFO_VERSION


def test_collect_windows_host_wsl_version_unavailable_everywhere(kit):
    runner = (
        kit.healthy().set(hw.WSL_VERSION, kit.ok("nothing useful\n")).remove(hw.WSLINFO_VERSION)
    )
    host = hw.collect_windows_host(runner)
    assert host.edition == "Microsoft Windows 11 Home"
    assert host.wsl_version is None
    assert host.unavailable["wsl_version"] == (
        "wsl.exe --version printed no WSL version; wslinfo: command not found"
    )


def test_collect_windows_host_decodes_utf16_error_text(kit, captured):
    """wsl.exe complains in UTF-16; the reason must be readable text."""
    runner = (
        kit.healthy()
        .set(
            hw.WSL_VERSION, kit.failed(255, stdout=captured("wsl_unknown_distribution.utf16le.bin"))
        )
        .remove(hw.WSLINFO_VERSION)
    )
    host = hw.collect_windows_host(runner)
    assert host.unavailable["wsl_version"].startswith(
        "wsl.exe exited with status 255: There is no distribution with the supplied name."
    )


# --------------------------------------------------------------------------
# WSL resource limits
# --------------------------------------------------------------------------


def _wslconfig_document(content: str | None, exists: bool = True) -> str:
    value = {"path": "C:\\Users\\user\\.wslconfig", "exists": exists, "content": content}
    return json.dumps({"wslconfig": {"ok": True, "value": value}})


@pytest.fixture
def linux(kit) -> hw.LinuxInfo:
    return hw.collect_linux(kit.healthy(), environ=kit.wsl_env)


@pytest.fixture
def windows(kit) -> hw.WindowsHostInfo:
    return hw.collect_windows_host(kit.healthy())


def test_collect_wsl_limits_without_wslconfig(kit, linux, windows):
    runner = kit.healthy()
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows, timeout=10)
    assert limits.available
    assert limits.wslconfig_path == "C:\\Users\\user\\.wslconfig"
    assert limits.wslconfig_exists is False
    assert limits.wslconfig is None
    assert limits.limits_source == "WSL defaults (no .wslconfig)"
    assert limits.effective_memory_bytes == 33363726336
    assert limits.effective_processors == 24
    assert limits.effective_swap_bytes == 8 * GIB
    assert limits.host_memory_bytes == 68135153664
    assert limits.host_logical_processors == 24
    assert limits.memory_fraction_of_host == pytest.approx(0.4897, abs=1e-4)
    assert limits.unavailable == {
        "wslconfig": "not applicable: C:\\Users\\user\\.wslconfig does not exist, "
        "so WSL defaults apply"
    }
    assert runner.calls == [(hw.WSLCONFIG_COMMAND, 30)]


def test_collect_wsl_limits_reads_configured_limits(kit, linux, windows, synthetic):
    runner = kit.healthy().set(
        hw.WSLCONFIG_COMMAND, kit.ok(_wslconfig_document(synthetic("wslconfig_with_limits.ini")))
    )
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows)
    assert limits.wslconfig_exists is True
    assert limits.wslconfig is not None
    assert limits.wslconfig.memory_bytes == 48 * GIB
    assert limits.wslconfig.processors == 16
    assert limits.wslconfig.swap_bytes == 0
    assert limits.limits_source == (
        ".wslconfig sets memory, processors, swap; WSL defaults for the rest"
    )
    assert limits.unavailable == {}


def test_collect_wsl_limits_config_without_limits(kit, linux, windows):
    runner = kit.healthy().set(
        hw.WSLCONFIG_COMMAND, kit.ok(_wslconfig_document("[wsl2]\nnetworkingMode=mirrored\n"))
    )
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows)
    assert limits.wslconfig == hw.WslConfig(settings={"networkingmode": "mirrored"})
    assert limits.limits_source == "WSL defaults (.wslconfig sets none of memory, processors, swap)"


def test_collect_wsl_limits_unreadable_file(kit, linux, windows):
    runner = kit.healthy().set(hw.WSLCONFIG_COMMAND, kit.ok(_wslconfig_document(None)))
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows)
    assert limits.wslconfig_exists is True
    assert limits.wslconfig is None
    assert limits.unavailable["wslconfig"] == "the file exists but its content could not be read"
    assert limits.effective_memory_bytes == 33363726336, "the VM figures do not depend on the file"


def test_collect_wsl_limits_survives_a_number_that_is_not_ascii_digits(kit, linux, windows):
    """Regression: "processors=²" raised in the parser and cost the whole WSL limits area."""
    runner = kit.healthy().set(
        hw.WSLCONFIG_COMMAND, kit.ok(_wslconfig_document("[wsl2]\nprocessors=²\nmemory=8GB\n"))
    )
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows)
    assert limits.available
    assert limits.effective_memory_bytes == 33363726336
    assert limits.wslconfig is not None
    assert limits.wslconfig.processors is None
    assert limits.wslconfig.settings["processors"] == "²", "the text is kept as written"
    assert limits.wslconfig.memory_bytes == 8 * GIB


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (None, "powershell.exe: command not found"),
        ("timed_out", "powershell.exe timed out after 60 s"),
        ("garbage", "powershell.exe output could not be parsed: no JSON object in the output"),
        (
            json.dumps({"wslconfig": {"ok": False, "error": "Access to the path is denied."}}),
            "Access to the path is denied.",
        ),
        (
            json.dumps({"other": 1}),
            "probe section 'wslconfig' is missing from the PowerShell output",
        ),
        (json.dumps({"wslconfig": {"ok": True, "value": None}}), "the probe returned no data"),
    ],
)
def test_collect_wsl_limits_when_the_file_cannot_be_checked(kit, linux, windows, response, reason):
    runner = kit.healthy()
    if response is None:
        runner.remove(hw.WSLCONFIG_COMMAND)
    elif response == "timed_out":
        runner.set(hw.WSLCONFIG_COMMAND, kit.timed_out)
    else:
        runner.set(hw.WSLCONFIG_COMMAND, kit.ok(response))
    limits = hw.collect_wsl_limits(runner, linux=linux, windows=windows)

    assert limits.available, "the limits observed in the VM are still reported"
    assert limits.wslconfig_exists is None
    assert limits.effective_processors == 24
    for name in ("wslconfig_path", "wslconfig_exists", "wslconfig", "limits_source"):
        assert limits.unavailable[name] == reason


def test_collect_wsl_limits_without_the_host_view(kit, linux):
    limits = hw.collect_wsl_limits(kit.healthy(), linux=linux, windows=None)
    assert limits.host_memory_bytes is None
    assert limits.memory_fraction_of_host is None
    assert limits.unavailable["host_memory_bytes"] == "the Windows host view was not collected"
    assert limits.unavailable["memory_fraction_of_host"] == (
        "needs both the VM memory and the host memory"
    )


def test_collect_wsl_limits_is_not_applicable_outside_wsl2(kit, linux):
    runner = kit.healthy()
    bare = kit.amend(linux, is_wsl=False, is_wsl2=False)
    limits = hw.collect_wsl_limits(runner, linux=bare)
    assert not limits.available
    assert limits.reason == "not applicable: not running under WSL 2"
    assert runner.calls == [], "nothing is asked of Windows when this is not WSL 2"


def test_collect_wsl_limits_when_wsl_status_is_unknown(kit, linux):
    runner = kit.healthy()
    unknown = kit.amend(linux, is_wsl2=None, unavailable={"is_wsl2": "uname: command not found"})
    limits = hw.collect_wsl_limits(runner, linux=unknown)
    assert not limits.available
    assert limits.reason == "could not determine whether this is WSL 2: uname: command not found"
    assert runner.calls == []


# --------------------------------------------------------------------------
# GPU
# --------------------------------------------------------------------------


def test_collect_gpu_healthy(kit):
    runner = kit.healthy()
    gpu = hw.collect_gpu(runner, timeout=9)
    assert gpu.available
    assert gpu.unavailable == {}
    (device,) = gpu.gpus
    assert device.name == "NVIDIA GeForce RTX 5090"
    assert device.driver_version == "621.24"
    assert (device.memory_total_mib, device.memory_used_mib) == (32607, 1961)
    assert (gpu.nvidia_smi_version, gpu.nvml_version, gpu.cuda_version) == (
        "620.73.02",
        "620.73",
        "13.5",
    )
    assert runner.calls == [(hw.NVIDIA_SMI_QUERY, 9), (hw.NVIDIA_SMI_VERSION, 9)]


def test_gpu_query_asks_for_plain_numbers():
    assert hw.NVIDIA_SMI_QUERY == (
        "nvidia-smi",
        "--query-gpu=index,name,driver_version,memory.total,memory.used,temperature.gpu,utilization.gpu",
        "--format=csv,noheader,nounits",
    )


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (None, "nvidia-smi: command not found"),
        ("timed_out", "nvidia-smi timed out after 20 s"),
        (("ok", ""), "nvidia-smi listed no GPUs"),
        (
            ("ok", "Segmentation fault maybe\n"),
            "nvidia-smi output could not be parsed: expected 7 columns, got 1: Segmentation fault maybe",
        ),
        (
            ("failed", 6, "No devices were found\n"),
            "nvidia-smi exited with status 6: No devices were found",
        ),
    ],
)
def test_collect_gpu_unavailable(kit, response, reason):
    runner = kit.healthy()
    if response is None:
        runner.remove_program("nvidia-smi")
    elif response == "timed_out":
        runner.set(hw.NVIDIA_SMI_QUERY, kit.timed_out)
    elif response[0] == "ok":
        runner.set(hw.NVIDIA_SMI_QUERY, kit.ok(response[1]))
    else:
        runner.set(hw.NVIDIA_SMI_QUERY, kit.failed(response[1], stdout=response[2]))
    gpu = hw.collect_gpu(runner)
    assert not gpu.available
    assert gpu.reason == reason
    assert gpu.gpus == []
    assert set(gpu.unavailable) == value_fields(hw.GpuInfo)
    assert hw.NVIDIA_SMI_VERSION not in runner.commands, "no second call once the first failed"


def test_collect_gpu_driver_not_running(kit, synthetic):
    runner = kit.healthy().set(
        hw.NVIDIA_SMI_QUERY, kit.failed(9, stdout=synthetic("nvidia_smi_no_driver.txt"))
    )
    gpu = hw.collect_gpu(runner)
    assert not gpu.available
    assert gpu.reason.startswith(
        "nvidia-smi exited with status 9: NVIDIA-SMI has failed because it couldn't communicate"
    )


def test_collect_gpu_keeps_devices_when_the_version_call_fails(kit):
    runner = kit.healthy().set(
        hw.NVIDIA_SMI_VERSION, kit.failed(1, stderr="Invalid option --version\n")
    )
    gpu = hw.collect_gpu(runner)
    assert gpu.available
    assert len(gpu.gpus) == 1
    assert gpu.nvidia_smi_version is None
    assert gpu.unavailable == dict.fromkeys(
        ("nvidia_smi_version", "nvml_version", "cuda_version"),
        "nvidia-smi exited with status 1: Invalid option --version",
    )


def test_collect_gpu_several_devices_with_unreadable_values(kit, synthetic):
    runner = kit.healthy()
    runner.set(hw.NVIDIA_SMI_QUERY, kit.ok(synthetic("nvidia_smi_query_two_gpus.csv")))
    runner.set(hw.NVIDIA_SMI_VERSION, kit.ok(synthetic("nvidia_smi_version_legacy.txt")))
    gpu = hw.collect_gpu(runner)
    assert [device.index for device in gpu.gpus] == [0, 1]
    assert gpu.gpus[1].temperature_c is None
    assert (gpu.nvidia_smi_version, gpu.cuda_version) == ("550.54.14", "12.4")
    assert gpu.gaps("gpu") == {
        "gpu.gpus[1].memory_used_mib": "nvidia-smi reported [N/A]",
        "gpu.gpus[1].temperature_c": "nvidia-smi reported [N/A]",
        "gpu.gpus[1].utilization_percent": "nvidia-smi reported [Not Supported]",
    }


# --------------------------------------------------------------------------
# Docker
# --------------------------------------------------------------------------


def test_collect_docker_healthy(kit):
    runner = kit.healthy()
    docker = hw.collect_docker(runner, timeout=11)
    assert docker.available
    assert docker.unavailable == {}
    assert docker.server_reachable is True
    assert (docker.client_version, docker.server_version) == ("29.9.2", "29.9.2")
    assert docker.platform_name == "Docker Desktop 4.97.0 (244584)"
    assert docker.operating_system == "Docker Desktop"
    assert (docker.cpus, docker.memory_bytes) == (24, 33363726336)
    assert docker.runtimes == ["io.containerd.runc.v2", "nvidia", "runc"]
    assert (docker.compose_version, docker.buildx_version) == ("v5.6.1", "v0.38.1")
    assert runner.calls == [(hw.DOCKER_INFO, 11), (hw.DOCKER_VERSION, 11)], (
        "plugin versions come from docker info, so the plugins are not run"
    )


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (None, "docker: command not found"),
        ("timed_out", "docker timed out after 20 s"),
        (
            ("ok", "not json"),
            "docker info output could not be parsed: no JSON object in the output",
        ),
        (
            (
                "failed",
                1,
                "",
                "permission denied while trying to connect to the Docker daemon socket\n",
            ),
            "docker exited with status 1: permission denied while trying to connect "
            "to the Docker daemon socket",
        ),
    ],
)
def test_collect_docker_unavailable(kit, response, reason):
    runner = kit.healthy()
    if response is None:
        runner.remove_program("docker")
    elif response == "timed_out":
        runner.set(hw.DOCKER_INFO, kit.timed_out)
    elif response[0] == "ok":
        runner.set(hw.DOCKER_INFO, kit.ok(response[1]))
    else:
        runner.set(hw.DOCKER_INFO, kit.failed(response[1], response[2], response[3]))
    docker = hw.collect_docker(runner)
    assert not docker.available
    assert docker.reason == reason
    assert docker.server_version is None
    assert set(docker.unavailable) == value_fields(hw.DockerInfo)
    assert runner.commands == [hw.DOCKER_INFO]


def test_collect_docker_daemon_down(kit, captured):
    runner = kit.healthy()
    runner.set(
        hw.DOCKER_INFO,
        kit.failed(
            1,
            stdout=captured("docker_info_daemon_down.json"),
            stderr=captured("docker_info_daemon_down.stderr.txt"),
        ),
    )
    runner.set(
        hw.DOCKER_VERSION,
        kit.failed(
            1,
            stdout=captured("docker_version_daemon_down.json"),
            stderr=captured("docker_version_daemon_down.stderr.txt"),
        ),
    )
    docker = hw.collect_docker(runner)

    assert docker.available, "the client is installed and answered"
    assert docker.server_reachable is False
    assert docker.client_version == "29.9.2"
    assert (docker.compose_version, docker.buildx_version) == ("v5.6.1", "v0.38.1")
    assert docker.server_version is None
    assert docker.cpus is None, "the zeros docker prints for a dead daemon are not measurements"
    assert docker.memory_bytes is None
    assert docker.images is None
    assert docker.unavailable["memory_bytes"].startswith(
        "Docker daemon not reachable: failed to connect to the docker API at "
        "unix:///nonexistent/docker.sock"
    )
    assert docker.unavailable["platform_name"] == docker.unavailable["server_version"]
    assert "{" not in "".join(docker.unavailable.values()), "no JSON leaks into a reason"


def test_collect_docker_asks_the_plugins_when_docker_info_does_not_list_them(kit, captured):
    document = json.loads(captured("docker_info.json"))
    del document["ClientInfo"]
    runner = kit.healthy().set(hw.DOCKER_INFO, kit.ok(json.dumps(document)))
    docker = hw.collect_docker(runner)
    assert docker.client_version == "29.9.2", "taken from docker version instead"
    assert (docker.compose_version, docker.buildx_version) == ("v5.6.1", "v0.38.1")
    assert runner.commands == [
        hw.DOCKER_INFO,
        hw.DOCKER_VERSION,
        hw.DOCKER_COMPOSE_VERSION,
        hw.DOCKER_BUILDX_VERSION,
    ]


def test_collect_docker_plugins_missing(kit, captured):
    document = json.loads(captured("docker_info.json"))
    document["ClientInfo"]["Plugins"] = []
    runner = kit.healthy().set(hw.DOCKER_INFO, kit.ok(json.dumps(document)))
    runner.set(
        hw.DOCKER_COMPOSE_VERSION,
        kit.failed(1, stderr="docker: unknown command: docker compose\n"),
    )
    runner.set(hw.DOCKER_BUILDX_VERSION, kit.ok("no version here\n"))
    docker = hw.collect_docker(runner)
    assert docker.compose_version is None
    assert docker.unavailable == {
        "compose_version": "docker exited with status 1: docker: unknown command: docker compose",
        "buildx_version": "no version in 'no version here'",
    }


def test_collect_docker_version_call_garbage(kit):
    runner = kit.healthy().set(hw.DOCKER_VERSION, kit.ok("garbage"))
    docker = hw.collect_docker(runner)
    assert docker.server_version == "29.9.2"
    assert docker.unavailable == {"platform_name": "docker version did not report it"}


# --------------------------------------------------------------------------
# Disks
# --------------------------------------------------------------------------


@pytest.fixture
def docker(kit) -> hw.DockerInfo:
    return hw.collect_docker(kit.healthy())


def collect_disks(kit, runner, linux, docker, repo=None) -> hw.DisksInfo:
    return hw.collect_disks(
        runner, repo_root=repo or kit.repo, linux=linux, docker=docker, timeout=10
    )


def test_collect_disks_healthy(kit, linux, docker):
    runner = kit.healthy()
    disks = collect_disks(kit, runner, linux, docker)

    repository = disks.repository
    assert repository.available
    assert repository.unavailable == {}
    assert repository.path == kit.repo
    assert repository.measured_in == "this Linux system"
    assert (repository.device, repository.filesystem_type, repository.mount_point) == (
        "/dev/sdd",
        "ext4",
        "/",
    )
    assert repository.size_bytes == 1055762868 * 1024
    assert repository.used_bytes == 45992548 * 1024
    assert repository.free_bytes == 956066848 * 1024
    assert repository.host_file == (
        "C:\\Users\\user\\AppData\\Local\\wsl\\{00000000-0000-0000-0000-000000000000}\\ext4.vhdx"
    )
    assert repository.host_file_bytes == 48483008512
    assert (repository.host_drive, repository.host_drive_free_bytes) == ("C:", 773827764224)

    data_root = disks.docker_data_root
    assert data_root.available
    assert data_root.unavailable == {}
    assert data_root.path == "/var/lib/docker"
    assert data_root.measured_in == "WSL distribution docker-desktop (Docker Desktop VM)"
    assert (data_root.device, data_root.filesystem_type) == ("/dev/sde", "ext4")
    assert data_root.mount_point == "/tmp/docker-desktop-root/var/lib"
    assert data_root.free_bytes == 980250988 * 1024
    assert (
        data_root.host_file
        == "C:\\Users\\user\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx"
    )
    assert data_root.host_file_bytes == 24656216064
    assert (data_root.host_drive, data_root.host_drive_free_bytes) == ("C:", 773827764224)

    assert runner.calls == [
        (hw.df_command(kit.repo), 10),
        (hw.DOCKER_DESKTOP_DF, 10),
        (hw.VIRTUAL_DISKS_COMMAND, 30),
    ]


def test_collect_disks_never_starts_docker_desktop_when_the_daemon_is_down(kit, linux, captured):
    docker_down = hw.parse_docker_info(
        captured("docker_info_daemon_down.json"), captured("docker_info_daemon_down.stderr.txt")
    )
    runner = kit.healthy()
    disks = collect_disks(kit, runner, linux, docker_down)
    assert hw.DOCKER_DESKTOP_DF not in runner.commands
    assert not disks.docker_data_root.available
    assert disks.docker_data_root.reason.startswith(
        "Docker's data root is unknown: Docker daemon not reachable"
    )
    assert disks.repository.available, "the repository does not depend on Docker"


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (
            None,
            "/var/lib/docker is inside the Docker Desktop VM, not in this distribution, and df in "
            "the WSL distribution docker-desktop failed: wsl.exe: command not found",
        ),
        (
            "timed_out",
            "/var/lib/docker is inside the Docker Desktop VM, not in this distribution, and df in "
            "the WSL distribution docker-desktop failed: wsl.exe timed out after 10 s",
        ),
        (
            "unknown-distribution",
            "/var/lib/docker is inside the Docker Desktop VM, not in this distribution, and df in "
            "the WSL distribution docker-desktop failed: wsl.exe exited with status 255: "
            "There is no distribution with the supplied name.",
        ),
        (
            "garbage",
            "/var/lib/docker is inside the Docker Desktop VM, not in this distribution, and df "
            "output from the WSL distribution docker-desktop could not be parsed: "
            "df output has no '<n>-blocks' header",
        ),
        (
            "no-match",
            "/var/lib/docker is inside the Docker Desktop VM, not in this distribution, and no "
            "block-device mount ending in /var/lib/docker or a parent of it was found in the "
            "WSL distribution docker-desktop",
        ),
    ],
)
def test_collect_disks_docker_desktop_disk_unmeasurable(
    kit, linux, docker, captured, response, reason
):
    runner = kit.healthy()
    if response is None:
        runner.remove(hw.DOCKER_DESKTOP_DF)
    elif response == "timed_out":
        runner.set(hw.DOCKER_DESKTOP_DF, kit.timed_out)
    elif response == "unknown-distribution":
        runner.set(
            hw.DOCKER_DESKTOP_DF,
            kit.failed(255, stdout=captured("wsl_unknown_distribution.utf16le.bin")),
        )
    elif response == "garbage":
        runner.set(hw.DOCKER_DESKTOP_DF, kit.ok("<3>WSL ERROR: something\n"))
    else:
        runner.set(hw.DOCKER_DESKTOP_DF, kit.ok(captured("df_repository.txt")))
    disks = collect_disks(kit, runner, linux, docker)

    data_root = disks.docker_data_root
    assert not data_root.available
    assert data_root.reason == reason
    assert data_root.path == "/var/lib/docker", "the path the daemon reported is still shown"
    assert data_root.size_bytes is None
    assert data_root.free_bytes is None
    assert data_root.unavailable["host_file"] == (
        "Docker's data root was not measured inside Docker Desktop"
    )
    assert disks.repository.available


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (None, "df: command not found"),
        ("timed_out", "df timed out after 10 s"),
        (
            "missing-path",
            "df exited with status 1: df: /nonexistent/path: No such file or directory",
        ),
        ("garbage", "df output could not be parsed: df output has no '<n>-blocks' header"),
        ("two-rows", "df printed 107 filesystem rows where one was expected"),
    ],
)
def test_collect_disks_repository_unmeasurable(kit, linux, docker, captured, response, reason):
    runner = kit.healthy()
    command = hw.df_command(kit.repo)
    if response is None:
        runner.remove(command)
    elif response == "timed_out":
        runner.set(command, kit.timed_out)
    elif response == "missing-path":
        runner.set(command, kit.failed(1, stderr=captured("df_missing_path.stderr.txt")))
    elif response == "garbage":
        runner.set(command, kit.ok("total nonsense\n"))
    else:
        runner.set(command, kit.ok(captured("df_docker_desktop.txt")))
    disks = collect_disks(kit, runner, linux, docker)

    repository = disks.repository
    assert not repository.available
    assert repository.reason == reason
    assert repository.path == kit.repo
    assert repository.free_bytes is None
    assert repository.unavailable["host_file"] == "the repository filesystem could not be measured"
    assert disks.docker_data_root.available, "Docker's disk does not depend on the repository's"


def test_collect_disks_virtual_disk_probe_fails(kit, linux, docker):
    runner = kit.healthy().set(hw.VIRTUAL_DISKS_COMMAND, kit.timed_out)
    disks = collect_disks(kit, runner, linux, docker)
    for usage in (disks.repository, disks.docker_data_root):
        assert usage.available, "df figures are still reported"
        assert usage.free_bytes is not None
        assert usage.host_file is None
        assert set(usage.unavailable) == {
            "host_file",
            "host_file_bytes",
            "host_drive",
            "host_drive_free_bytes",
        }
        assert set(usage.unavailable.values()) == {
            "Windows virtual-disk probe failed: powershell.exe timed out after 30 s"
        }


def test_collect_disks_distribution_not_registered(kit, linux, docker, captured):
    document = json.loads(captured("virtual_disks.json"))
    document["distributions"]["value"] = document["distributions"]["value"][1:]
    document["docker_data"]["value"]["vhd_bytes"] = None
    runner = kit.healthy().set(hw.VIRTUAL_DISKS_COMMAND, kit.ok(json.dumps(document)))
    disks = collect_disks(kit, runner, linux, docker)
    assert disks.repository.unavailable["host_file"] == (
        "no WSL distribution named Ubuntu is registered for this Windows user"
    )
    assert disks.docker_data_root.host_file is None
    assert disks.docker_data_root.unavailable["host_drive_free_bytes"] == (
        "no Docker data disk at its default location "
        "C:\\Users\\user\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx"
    )


def test_collect_disks_older_docker_desktop_keeps_data_in_its_own_distribution(
    kit, linux, docker, captured
):
    document = json.loads(captured("virtual_disks.json"))
    document["docker_data"]["value"]["vhd_bytes"] = None
    document["distributions"]["value"].append(
        {
            "name": "docker-desktop-data",
            "vhd_path": "D:\\wsl\\docker-data\\ext4.vhdx",
            "vhd_bytes": 5 * GIB,
        }
    )
    document["logical_disks"]["value"] = [
        document["logical_disks"]["value"],
        {"DeviceID": "D:", "FileSystem": "NTFS", "Size": 4000 * GIB, "FreeSpace": 3000 * GIB},
    ]
    runner = kit.healthy().set(hw.VIRTUAL_DISKS_COMMAND, kit.ok(json.dumps(document)))
    data_root = collect_disks(kit, runner, linux, docker).docker_data_root
    assert data_root.host_file == "D:\\wsl\\docker-data\\ext4.vhdx"
    assert (data_root.host_file_bytes, data_root.host_drive) == (5 * GIB, "D:")
    assert data_root.host_drive_free_bytes == 3000 * GIB


def test_collect_disks_repository_on_a_windows_drive(kit, linux, docker, captured):
    repo = "/mnt/c/work/CascadeBench"
    text = captured("df_device_with_spaces.txt").replace(
        "C:\\Program Files\\Docker\\Docker\\resources", "C:\\"
    )
    runner = kit.healthy().set(hw.df_command(repo), kit.ok(text))
    repository = collect_disks(kit, runner, linux, docker, repo=repo).repository
    assert (repository.device, repository.filesystem_type) == ("C:\\", "9p")
    assert repository.host_file is None
    assert repository.unavailable == {
        "host_file": "not applicable: the repository is on Windows drive C:, not in a virtual disk",
        "host_file_bytes": "not applicable: the repository is on Windows drive C:, not in a virtual disk",
    }
    assert (repository.host_drive, repository.host_drive_free_bytes) == ("C:", 773827764224)


def test_collect_disks_repository_on_another_mounted_disk(kit, linux, docker):
    repo = "/mnt/wsl/data/CascadeBench"
    text = (
        "Filesystem     Type 1024-blocks     Used Available Capacity Mounted on\n"
        "/dev/sdg1      ext4   960302804 10240000 901210000       2% /mnt/wsl/data\n"
    )
    runner = kit.healthy().set(hw.df_command(repo), kit.ok(text))
    repository = collect_disks(kit, runner, linux, docker, repo=repo).repository
    assert repository.free_bytes == 901210000 * 1024
    assert repository.unavailable["host_drive"] == (
        "the repository is on /dev/sdg1 mounted at /mnt/wsl/data, which is not the "
        "distribution's root disk, so its Windows backing is unknown"
    )


def test_collect_disks_native_docker_engine(kit, linux, docker, synthetic):
    bare = kit.amend(linux, kernel="6.14.0-37-generic", is_wsl=False, is_wsl2=False)
    native = kit.amend(
        docker, operating_system="Ubuntu 26.04 LTS", kernel_version="6.14.0-37-generic"
    )
    runner = kit.healthy().set(
        hw.df_command("/var/lib/docker"), kit.ok(synthetic("df_native_docker.txt"))
    )
    disks = collect_disks(kit, runner, bare, native)

    data_root = disks.docker_data_root
    assert data_root.available
    assert data_root.measured_in == "this Linux system"
    assert (data_root.device, data_root.mount_point) == ("/dev/nvme0n1p2", "/")
    assert data_root.free_bytes == 723753980 * 1024
    not_applicable = "not applicable: not running under WSL 2, so there is no Windows backing file"
    assert set(data_root.unavailable.values()) == {not_applicable}
    assert set(disks.repository.unavailable.values()) == {not_applicable}
    assert runner.commands == [hw.df_command(kit.repo), hw.df_command("/var/lib/docker")], (
        "no Windows program is run outside WSL"
    )


def test_collect_disks_remote_docker_daemon_is_not_measured_locally(kit, linux, docker):
    remote = kit.amend(
        docker, operating_system="Debian GNU/Linux 13", kernel_version="6.12.0-amd64"
    )
    runner = kit.healthy().set(hw.df_command("/var/lib/docker"), kit.ok("should never be asked"))
    data_root = collect_disks(kit, runner, linux, remote).docker_data_root
    assert not data_root.available
    assert data_root.reason == (
        "the Docker daemon runs kernel 6.12.0-amd64 but this system runs "
        "6.6.87.2-microsoft-standard-WSL2, so /var/lib/docker is on another machine"
    )
    assert hw.df_command("/var/lib/docker") not in runner.commands


def test_collect_disks_docker_desktop_outside_wsl(kit, linux, docker):
    bare = kit.amend(linux, is_wsl=False, is_wsl2=False)
    runner = kit.healthy()
    data_root = collect_disks(kit, runner, bare, docker).docker_data_root
    assert not data_root.available
    assert data_root.reason == (
        "/var/lib/docker is inside the Docker Desktop VM, which cannot be reached from a "
        "system that is not WSL 2"
    )
    assert hw.DOCKER_DESKTOP_DF not in runner.commands


def test_collect_disks_when_wsl_status_is_unknown(kit, linux, docker):
    unknown = kit.amend(linux, is_wsl2=None, unavailable={"is_wsl2": "uname: command not found"})
    runner = kit.healthy()
    disks = collect_disks(kit, runner, unknown, docker)
    assert disks.repository.unavailable["host_file"] == (
        "could not determine whether this is WSL 2, so the Windows backing is unknown"
    )
    # Regression: this used to say "a system that is not WSL 2", which was not known.
    assert disks.docker_data_root.reason == (
        "/var/lib/docker is inside the Docker Desktop VM, and whether this system is WSL 2 "
        "and shares that VM could not be determined"
    )
    assert hw.DOCKER_DESKTOP_DF not in runner.commands


def test_collect_disks_docker_desktop_on_another_kernel_is_not_measured_here(kit, linux, docker):
    """Regression: any "Docker Desktop" daemon was measured in the local docker-desktop distro.

    A daemon on the Hyper-V backend or on another machine runs a different kernel.
    The local distribution's disk is not its data root, and asking for it could
    start a distribution that is not running.
    """
    elsewhere = kit.amend(docker, kernel_version="6.10.14-linuxkit")
    runner = kit.healthy()
    data_root = collect_disks(kit, runner, linux, elsewhere).docker_data_root
    assert not data_root.available
    assert data_root.reason == (
        "the Docker Desktop daemon runs kernel 6.10.14-linuxkit but this WSL 2 system runs "
        "6.6.87.2-microsoft-standard-WSL2, so /var/lib/docker is not on a disk of this system"
    )
    assert data_root.path == "/var/lib/docker"
    assert data_root.size_bytes is None and data_root.free_bytes is None
    assert data_root.host_file is None
    assert hw.DOCKER_DESKTOP_DF not in runner.commands


def test_collect_disks_docker_desktop_with_an_unknown_kernel_is_not_measured_here(
    kit, linux, docker
):
    unknown = kit.amend(
        docker, kernel_version=None, unavailable={"kernel_version": "docker info did not report it"}
    )
    runner = kit.healthy()
    data_root = collect_disks(kit, runner, linux, unknown).docker_data_root
    assert not data_root.available
    assert data_root.reason == (
        "/var/lib/docker is inside the Docker Desktop VM, and whether that VM is this WSL 2 "
        "system could not be checked because the daemon's kernel is unknown "
        "(docker info did not report it)"
    )
    assert hw.DOCKER_DESKTOP_DF not in runner.commands


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


def test_collect_tools_healthy(kit):
    runner = kit.healthy()
    tools = hw.collect_tools(
        runner, timeout=6, python="CPython 3.13.18", python_executable="/venv/bin/python"
    )
    assert tools.available
    assert tools.unavailable == {}
    assert tools.model_dump(exclude={"available", "reason", "unavailable"}) == {
        "python": "CPython 3.13.18",
        "python_executable": "/venv/bin/python",
        "uv": "0.13.13",
        "harbor": "0.28.0",
        "git": "2.53.0",
    }
    assert runner.calls == [(hw.UV_VERSION, 6), (hw.HARBOR_VERSION, 6), (hw.GIT_VERSION, 6)]


def test_collect_tools_describes_the_running_interpreter(kit):
    import platform

    tools = hw.collect_tools(kit.healthy())
    assert tools.python == f"{platform.python_implementation()} {platform.python_version()}"
    assert tools.python_executable == sys.executable


def test_collect_tools_failures_are_per_tool(kit):
    runner = kit.healthy()
    runner.remove(hw.UV_VERSION)
    runner.set(hw.HARBOR_VERSION, kit.timed_out)
    runner.set(hw.GIT_VERSION, kit.ok("git: 'version' is not a git command\n"))
    tools = hw.collect_tools(runner, timeout=20)
    assert tools.available
    assert (tools.uv, tools.harbor, tools.git) == (None, None, None)
    assert tools.unavailable == {
        "uv": "uv: command not found",
        "harbor": "harbor timed out after 20 s",
        "git": "no version number in 'git: 'version' is not a git command'",
    }


def test_collect_tools_non_zero_exit_and_silence(kit):
    runner = kit.healthy()
    runner.set(hw.UV_VERSION, kit.failed(2, stderr="error: unexpected argument\n"))
    runner.set(hw.GIT_VERSION, kit.ok(""))
    tools = hw.collect_tools(runner)
    assert tools.unavailable == {
        "uv": "uv exited with status 2: error: unexpected argument",
        "git": "git printed nothing",
    }


# --------------------------------------------------------------------------
# Real commands, as a smoke test that the fake answers are shaped like reality
# --------------------------------------------------------------------------


def test_uname_and_df_agree_with_the_parsers(tmp_path):
    """Runs two harmless local commands for real: uname and df on a temp directory."""
    linux_kernel = subprocess.run(
        ["uname", "-r"], capture_output=True, text=True, check=True, timeout=10
    ).stdout
    result = hw.run_command(hw.UNAME_RELEASE, 10)
    assert result.ok
    assert result.stdout == linux_kernel

    usage = hw.run_command(hw.df_command(str(tmp_path)), 10)
    assert usage.ok
    (row,) = hw.parse_df(usage.stdout)
    assert row.size_bytes >= row.free_bytes >= 0
    assert row.mount_point.startswith("/")

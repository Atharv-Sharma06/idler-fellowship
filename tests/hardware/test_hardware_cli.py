"""Command line of cascadebench.hardware and the scripts/diagnose.sh wrapper."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cascadebench import hardware as hw

REPO_ROOT = Path(__file__).resolve().parents[2]
GIB = 1 << 30


@pytest.fixture
def cli(kit, captured, tmp_path, monkeypatch):
    """Run ``main`` against the healthy fake machine with ``tmp_path`` as the repository."""
    for name, value in kit.wsl_env.items():
        monkeypatch.setenv(name, value)
    repo = tmp_path / "repo"
    repo.mkdir()
    runner = kit.healthy().set(
        hw.df_command(str(repo.resolve())), kit.ok(captured("df_repository.txt"))
    )
    io_calls: list[Path] = []

    def fake_io_test(directory: Path) -> hw.IoTestResult:
        io_calls.append(directory)
        return hw.IoTestResult(
            directory=str(directory),
            size_bytes=GIB,
            write_seconds=1.0,
            read_seconds=0.5,
            write_mb_per_s=1073.7,
            read_mb_per_s=2147.5,
            page_cache_dropped=True,
        )

    def run(*args: str) -> SimpleNamespace:
        out, err = io.StringIO(), io.StringIO()
        code = hw.main(
            ["--repo-root", str(repo), *args],
            runner=runner,
            io_test_runner=fake_io_test,
            stdout=out,
            stderr=err,
        )
        return SimpleNamespace(code=code, out=out.getvalue(), err=err.getvalue())

    return SimpleNamespace(run=run, runner=runner, repo=repo, io_calls=io_calls, tmp=tmp_path)


def test_default_prints_the_markdown_report_and_writes_nothing(cli):
    result = cli.run()
    assert result.code == 0
    assert result.out.startswith("# Hardware and software environment\n")
    assert "## Findings" in result.out
    assert result.err == ""
    assert list(cli.repo.iterdir()) == []
    assert cli.io_calls == [], "the I/O test is off by default"


def test_json_and_markdown_files_are_written(cli):
    json_path = cli.tmp / "out" / "nested" / "hardware.json"
    markdown_path = cli.tmp / "docs" / "HARDWARE.md"
    result = cli.run("--json", str(json_path), "--markdown", str(markdown_path))
    assert result.code == 0

    assert markdown_path.read_text(encoding="utf-8") == result.out, (
        "file and stdout are the same report"
    )
    assert b"\r" not in markdown_path.read_bytes()
    assert b"\r" not in json_path.read_bytes()
    report = hw.HardwareReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert report.repository_root == str(cli.repo.resolve())
    assert report.linux.memory_total_bytes == 33363726336
    assert report.to_markdown() == result.out


def test_quiet_prints_nothing_but_still_writes(cli):
    json_path = cli.tmp / "hardware.json"
    result = cli.run("--quiet", "--json", str(json_path))
    assert (result.code, result.out, result.err) == (0, "", "")
    assert json.loads(json_path.read_text())["schema_version"] == 1


def test_a_failed_expectation_gives_a_non_zero_exit_status(cli):
    result = cli.run("--expect-gpu", "RTX 9999")
    assert result.code == 1
    assert "| FAIL | `gpu.name` |" in result.out


def test_quiet_reports_failures_on_stderr(cli):
    result = cli.run("--quiet", "--expect-gpu", "RTX 9999", "--per-trial-memory-gib", "64")
    assert result.code == 1
    assert result.out == ""
    assert result.err.splitlines() == [
        "FAIL gpu.name: The GPU is NVIDIA GeForce RTX 5090, which does not match the expected "
        "'RTX 9999'.",
        "FAIL capacity.concurrency: Memory does not allow even one trial: floor((31.07 GiB from "
        "Docker daemon and Linux MemTotal - 8 GiB headroom) / 64 GiB per trial) = 0.",
    ]


def test_warnings_alone_do_not_change_the_exit_status(cli):
    result = cli.run()
    assert "| WARN | `wsl.memory` |" in result.out
    assert result.code == 0


def test_the_distribution_and_docker_platform_are_part_of_the_expected_machine(cli):
    """Regression: neither was compared, so a different distribution or engine exited 0."""
    assert cli.run("--quiet").code == 0, "this machine is Ubuntu with Docker Desktop"

    result = cli.run("--quiet", "--expect-distribution", "debian")
    assert result.code == 1
    assert result.err.startswith("FAIL distribution: The Linux distribution is Ubuntu 26.04 LTS")

    result = cli.run("--quiet", "--expect-docker-platform", "Rancher Desktop")
    assert result.code == 1
    assert result.err.startswith("FAIL docker.platform: The Docker daemon is Docker Desktop")

    result = cli.run("--expect-distribution", "", "--expect-docker-platform", "")
    assert result.code == 0
    assert "| Expected Linux distribution | any |" in result.out
    assert "| Expected Docker platform | any |" in result.out
    assert "`distribution`" not in result.out
    assert "`docker.platform`" not in result.out


def fail_lines(markdown: str) -> list[str]:
    return [line for line in markdown.splitlines() if line.startswith("| FAIL |")]


def _less_vram(kit, captured, synthetic):
    return kit.healthy().set(
        hw.NVIDIA_SMI_QUERY, kit.ok("0, NVIDIA GeForce RTX 5090, 621.24, 24564, 1961, 38.90, 0\n")
    )


def _unreadable_vram(kit, captured, synthetic):
    return kit.healthy().set(
        hw.NVIDIA_SMI_QUERY, kit.ok("0, NVIDIA GeForce RTX 5090, 621.24, [N/A], [N/A], 38.90, 0\n")
    )


def _no_nvidia_smi(kit, captured, synthetic):
    return kit.healthy().remove_program("nvidia-smi")


def _nvidia_driver_down(kit, captured, synthetic):
    return kit.healthy().set(
        hw.NVIDIA_SMI_QUERY, kit.failed(9, stdout=synthetic("nvidia_smi_no_driver.txt"))
    )


def _docker_daemon_down(kit, captured, synthetic):
    return (
        kit.healthy()
        .set(
            hw.DOCKER_INFO,
            kit.failed(
                1,
                stdout=captured("docker_info_daemon_down.json"),
                stderr=captured("docker_info_daemon_down.stderr.txt"),
            ),
        )
        .set(
            hw.DOCKER_VERSION,
            kit.failed(
                1,
                stdout=captured("docker_version_daemon_down.json"),
                stderr=captured("docker_version_daemon_down.stderr.txt"),
            ),
        )
    )


def _no_docker(kit, captured, synthetic):
    return kit.healthy().remove_program("docker")


def _docker_times_out(kit, captured, synthetic):
    return kit.healthy().set(hw.DOCKER_INFO, kit.timed_out)


def _bare_metal_linux(kit, captured, synthetic):
    runner = kit.healthy().set(hw.UNAME_RELEASE, kit.ok("6.14.0-37-generic\n"))
    return runner.remove_program("powershell.exe").remove_program("wsl.exe")


def _wsl1(kit, captured, synthetic):
    return kit.healthy().set(hw.UNAME_RELEASE, kit.ok("4.4.0-19041-Microsoft\n"))


def _nothing_installed(kit, captured, synthetic):
    return kit.FakeRunner()


ADVERSARIAL_MACHINES = [
    # (machine, WSL variables set, arguments, checks that must be "fail")
    (_less_vram, True, [], {"gpu.vram"}),
    (_less_vram, True, ["--min-vram-gib", "24"], set()),
    (_unreadable_vram, True, [], set()),
    (_no_nvidia_smi, True, [], {"gpu.name"}),
    (_no_nvidia_smi, True, ["--expect-gpu", "", "--min-vram-gib", "0"], set()),
    (_nvidia_driver_down, True, [], {"gpu.name"}),
    (_docker_daemon_down, True, [], {"docker"}),
    (_docker_daemon_down, True, ["--no-require-docker"], set()),
    (_no_docker, True, [], {"docker"}),
    (_docker_times_out, True, [], {"docker"}),
    (_bare_metal_linux, False, [], {"wsl2", "host.ram"}),
    (_bare_metal_linux, False, ["--no-require-wsl2", "--min-host-ram-gib", "16"], set()),
    (_wsl1, True, [], {"wsl2"}),
    (_nothing_installed, False, [], {"gpu.name", "docker"}),
    (
        _nothing_installed,
        False,
        ["--no-require-wsl2", "--no-require-docker", "--expect-gpu", "", "--min-vram-gib", "0"],
        set(),
    ),
]


@pytest.mark.parametrize(
    ("machine", "wsl_variables", "arguments", "failing"),
    ADVERSARIAL_MACHINES,
    ids=[
        f"{machine.__name__.strip('_')}{' ' + ' '.join(arguments) if arguments else ''}"
        for machine, _, arguments, _ in ADVERSARIAL_MACHINES
    ],
)
def test_exit_status_is_one_exactly_when_a_finding_fails(
    cli, kit, captured, synthetic, monkeypatch, machine, wsl_variables, arguments, failing
):
    """A GPU with less VRAM, a non-WSL Linux, Docker unreachable, nvidia-smi absent, and more."""
    if not wsl_variables:
        for name in kit.wsl_env:
            monkeypatch.delenv(name)
    runner = machine(kit, captured, synthetic)
    runner.set(hw.df_command(str(cli.repo.resolve())), kit.ok(captured("df_repository.txt")))
    out, err = io.StringIO(), io.StringIO()
    code = hw.main(
        ["--repo-root", str(cli.repo), *arguments], runner=runner, stdout=out, stderr=err
    )
    failed = {line.split("|")[2].strip().strip("`") for line in fail_lines(out.getvalue())}
    assert failed == failing
    assert code == (1 if failing else 0)
    assert err.getvalue() == ""


def test_a_machine_without_a_gpu_passes_only_when_none_is_expected(cli):
    cli.runner.remove_program("nvidia-smi")
    assert cli.run("--quiet").code == 1
    assert cli.run("--quiet", "--expect-gpu", "").code == 1, "32 GiB of VRAM is still expected"
    assert cli.run("--quiet", "--expect-gpu", "", "--min-vram-gib", "0").code == 0


def test_expectation_options_reach_the_report(cli):
    json_path = cli.tmp / "hardware.json"
    result = cli.run(
        "--quiet",
        "--json", str(json_path),
        "--expect-gpu", "geforce",
        "--min-vram-gib", "24",
        "--min-host-ram-gib", "32",
        "--expect-arch", "amd64",
        "--expect-distribution", "Ubuntu",
        "--no-require-wsl2",
        "--no-require-docker",
        "--expect-docker-platform", "desktop",
        "--nominal-tolerance", "0.05",
        "--memory-headroom-gib", "4",
        "--per-trial-memory-gib", "2.5",
        "--timeout", "7",
    )  # fmt: skip
    assert result.code == 0
    report = hw.HardwareReport.model_validate_json(json_path.read_text())
    assert report.expected == hw.ExpectedSpec(
        gpu_name_contains="geforce",
        min_vram_gib=24,
        min_host_ram_gib=32,
        architecture="amd64",
        distribution_id="Ubuntu",
        require_wsl2=False,
        require_docker=False,
        docker_platform_contains="desktop",
        nominal_tolerance=0.05,
        memory_headroom_gib=4,
        per_trial_memory_gib=2.5,
    )
    assert report.capacity.max_concurrent_trials == 10
    assert {timeout for _, timeout in cli.runner.calls} == {7, 21}


def test_defaults_match_the_expected_workstation(cli):
    json_path = cli.tmp / "hardware.json"
    cli.run("--quiet", "--json", str(json_path))
    report = hw.HardwareReport.model_validate_json(json_path.read_text())
    assert report.expected == hw.ExpectedSpec()
    assert {timeout for _, timeout in cli.runner.calls} == {20, 60}


def test_io_test_flag_runs_the_test_under_the_repository(cli):
    result = cli.run("--io-test")
    assert result.code == 0
    assert cli.io_calls == [cli.repo.resolve() / ".scratch"]
    assert "| Write, including fsync | 1073.7 MB/s |" in result.out
    assert not (cli.repo / ".scratch").exists(), (
        "the stub wrote nothing; the real test is not run here"
    )


@pytest.mark.parametrize(
    "arguments",
    [
        ["--per-trial-memory-gib", "0"],
        ["--per-trial-memory-gib", "-2"],
        ["--memory-headroom-gib", "-1"],
        ["--min-vram-gib", "-1"],
        ["--nominal-tolerance", "1.5"],
        ["--timeout", "0"],
        ["--timeout", "inf"],
        ["--min-host-ram-gib", "lots"],
        ["--per-trial-memory-gib", "nan"],
        ["--memory-headroom-gib", "inf"],
        ["--no-such-option"],
        ["--json"],
        # Regressions: these passed the argument checks and crashed after collecting.
        ["--per-trial-memory-gib", "0.0000000001"],
        ["--per-trial-memory-gib", "5e-324"],
        ["--per-trial-memory-gib", "1e305"],
        ["--memory-headroom-gib", "1e305"],
        ["--min-vram-gib", "1e306"],
        ["--min-host-ram-gib", "1e305"],
    ],
)
def test_invalid_arguments_are_usage_errors(cli, arguments, capsys):
    with pytest.raises(SystemExit) as raised:
        cli.run(*arguments)
    assert raised.value.code == 2
    assert "usage:" in capsys.readouterr().err
    assert cli.runner.calls == [], "nothing is collected when the arguments are wrong"


def test_size_limits_name_the_problem(cli, capsys):
    with pytest.raises(SystemExit):
        cli.run("--per-trial-memory-gib", "0.0000000001")
    assert (
        "argument --per-trial-memory-gib: 0.0000000001 GiB is less than one byte"
        in capsys.readouterr().err
    )
    with pytest.raises(SystemExit):
        cli.run("--memory-headroom-gib", "1e305")
    assert (
        "argument --memory-headroom-gib: 1e305 is above the limit of 2**30 GiB"
        in capsys.readouterr().err
    )


@pytest.mark.parametrize(
    ("arguments", "count"),
    [
        (["--per-trial-memory-gib", str(1 / GIB), "--memory-headroom-gib", "0"], 33363726336),
        (["--per-trial-memory-gib", str(float(GIB))], 0),
        (["--memory-headroom-gib", str(float(GIB))], 0),
    ],
    ids=["one-byte trials", "largest trials", "largest headroom"],
)
def test_the_extreme_sizes_that_are_accepted_give_a_report(cli, arguments, count):
    json_path = cli.tmp / "hardware.json"
    result = cli.run("--json", str(json_path), *arguments)
    report = hw.HardwareReport.model_validate_json(json_path.read_text())
    assert report.capacity.max_concurrent_trials == count
    assert result.code == (0 if count else 1), "no trial fits: that is a failed finding"
    assert "## Findings" in result.out


def test_a_spec_rule_the_arguments_do_not_mirror_is_still_a_usage_error(cli, capsys, monkeypatch):
    """Whatever the spec rejects is a usage error, not a traceback after collecting."""
    monkeypatch.setattr(hw, "MAX_SPEC_GIB", 1e300)
    with pytest.raises(SystemExit) as raised:
        cli.run("--memory-headroom-gib", "1e200")
    assert raised.value.code == 2
    assert "the expected machine is not valid: memory_headroom_gib:" in capsys.readouterr().err
    assert cli.runner.calls == []


def test_usage_errors_name_the_problem(cli, capsys):
    with pytest.raises(SystemExit):
        cli.run("--min-host-ram-gib", "lots")
    assert "argument --min-host-ram-gib: lots is not a number" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.run("--per-trial-memory-gib", "nan")
    assert "nan is not a finite number" in capsys.readouterr().err


def test_unwritable_output_path_is_an_error_not_a_traceback(cli):
    blocker = cli.tmp / "a-file"
    blocker.write_text("x")
    result = cli.run("--quiet", "--json", str(blocker / "hardware.json"))
    assert result.code == 2
    assert result.err.startswith("error: could not write the report: ")


@pytest.mark.parametrize("encoding", ["ascii", "cp437", "utf-8"])
def test_the_report_prints_on_a_stream_that_cannot_encode_all_of_it(cli, encoding):
    """Regression: with PYTHONIOENCODING=ascii the degree sign ended the run in a traceback."""
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding=encoding, newline="\n")
    markdown_path = cli.tmp / "HARDWARE.md"
    code = hw.main(
        ["--repo-root", str(cli.repo), "--markdown", str(markdown_path)],
        runner=cli.runner,
        stdout=stream,
        stderr=io.StringIO(),
    )
    stream.flush()
    printed = raw.getvalue().decode(encoding)
    written = markdown_path.read_text(encoding="utf-8")

    assert code == 0
    assert "| GPU 0 temperature | 38.9 °C |" in written, "the file is always UTF-8"
    if encoding == "ascii":
        assert "| GPU 0 temperature | 38.9 \\xb0C |" in printed
        assert printed == written.replace("°", "\\xb0")
    else:
        assert printed == written


def test_repo_root_defaults_to_the_environment_variable(kit, captured, tmp_path, monkeypatch):
    repo = tmp_path / "from-env"
    repo.mkdir()
    monkeypatch.setenv("CASCADEBENCH_ROOT", str(repo))
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    runner = kit.healthy().set(
        hw.df_command(str(repo.resolve())), kit.ok(captured("df_repository.txt"))
    )
    out = io.StringIO()
    assert hw.main([], runner=runner, stdout=out, stderr=io.StringIO()) == 0
    assert f"for the repository at `{repo.resolve()}`" in out.getvalue()


def test_find_repo_root(tmp_path):
    """The search an installed copy does (``module_file=None``): the variable, then parents."""
    project = tmp_path / "project"
    deep = project / "src" / "package"
    deep.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def find(start, environ):
        return hw.find_repo_root(start, environ, module_file=None)

    assert find(deep, {}) == project
    assert find(project, {}) == project
    assert find(deep, {"CASCADEBENCH_ROOT": str(elsewhere)}) == elsewhere
    assert find(deep, {"CASCADEBENCH_ROOT": ""}) == project
    lonely = tmp_path / "lonely"
    lonely.mkdir()
    found = find(lonely, {})
    assert found is None or (found / "pyproject.toml").is_file(), (
        "a directory that is in no project is never taken for a repository"
    )


def test_find_repo_root_prefers_the_checkout_the_module_runs_from(tmp_path):
    """Regression: run from /tmp or from another project, that directory was "the repository"."""
    checkout = tmp_path / "CascadeBench"
    module = checkout / "src" / "cascadebench" / "hardware.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    (checkout / "pyproject.toml").write_text("[project]\nname = 'cascadebench'\n")
    other = tmp_path / "other-project"
    other.mkdir()
    (other / "pyproject.toml").write_text("[project]\nname = 'something-else'\n")
    lonely = tmp_path / "lonely"
    lonely.mkdir()

    assert hw.find_repo_root(other, {}, module_file=module) == checkout
    assert hw.find_repo_root(lonely, {}, module_file=str(module)) == checkout
    assert hw.find_repo_root(other, {"CASCADEBENCH_ROOT": str(lonely)}, module_file=module) == (
        lonely
    ), "an explicit root still wins"


def test_find_repo_root_ignores_a_module_that_is_not_in_a_checkout(tmp_path):
    """An installed copy sits in site-packages: no src directory, no pyproject.toml above it."""
    installed = tmp_path / "venv" / "lib" / "site-packages" / "cascadebench" / "hardware.py"
    installed.parent.mkdir(parents=True)
    installed.write_text("")
    no_pyproject = tmp_path / "bare" / "src" / "cascadebench" / "hardware.py"
    no_pyproject.parent.mkdir(parents=True)
    no_pyproject.write_text("")
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text("[project]\n")

    for module in (installed, no_pyproject):
        assert hw.find_repo_root(project, {}, module_file=module) == project


def test_this_module_finds_its_own_checkout_from_anywhere(tmp_path):
    assert hw.find_repo_root(tmp_path, {}) == REPO_ROOT
    assert hw.find_repo_root(Path("/"), {}) == REPO_ROOT


def test_repo_root_defaults_to_the_checkout_whatever_the_current_directory(
    kit, captured, tmp_path, monkeypatch
):
    """Regression: `python -m cascadebench.hardware` in /tmp reported "the repository at /tmp"."""
    other = tmp_path / "other-project"
    other.mkdir()
    (other / "pyproject.toml").write_text("[project]\nname = 'something-else'\n")
    monkeypatch.chdir(other)
    monkeypatch.delenv("CASCADEBENCH_ROOT", raising=False)
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    runner = kit.healthy().set(hw.df_command(str(REPO_ROOT)), kit.ok(captured("df_repository.txt")))
    io_calls: list[Path] = []

    def fake_io_test(directory: Path) -> hw.IoTestResult:
        io_calls.append(directory)
        return hw.IoTestResult(available=False, reason="stub: nothing is written")

    out = io.StringIO()
    code = hw.main(
        ["--io-test"], runner=runner, io_test_runner=fake_io_test, stdout=out, stderr=io.StringIO()
    )
    assert code == 0
    assert f"for the repository at `{REPO_ROOT}`" in out.getvalue()
    assert io_calls == [REPO_ROOT / ".scratch"], "the I/O test stays inside the repository"
    assert hw.df_command(str(other)) not in runner.commands
    assert list(other.iterdir()) == [other / "pyproject.toml"], "nothing was created here"


def test_no_repository_root_is_a_usage_error_not_a_guess(cli, capsys, monkeypatch, tmp_path):
    """An installed copy run outside any project has no repository: it must be named."""
    monkeypatch.setattr(hw, "find_repo_root", lambda start, environ: None)
    monkeypatch.chdir(tmp_path)
    io_calls: list[Path] = []
    with pytest.raises(SystemExit) as raised:
        hw.main(
            ["--io-test"],
            runner=cli.runner,
            io_test_runner=io_calls.append,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
    assert raised.value.code == 2
    assert "no repository root was found" in capsys.readouterr().err
    assert cli.runner.calls == [], "nothing is collected"
    assert io_calls == [], "and the I/O test has nowhere to write"
    assert list(tmp_path.iterdir()) == [cli.repo]


@pytest.mark.parametrize("how", ["--repo-root", "CASCADEBENCH_ROOT"])
def test_a_repository_root_that_is_not_a_directory_is_a_usage_error(cli, capsys, monkeypatch, how):
    """Regression: a mistyped root gave a report "for the repository at" a path that is not there."""
    missing = cli.tmp / "no" / "such" / "checkout"
    io_calls: list[Path] = []
    arguments = ["--io-test"]
    if how == "--repo-root":
        arguments += ["--repo-root", str(missing)]
    else:
        monkeypatch.setenv("CASCADEBENCH_ROOT", str(missing))
    with pytest.raises(SystemExit) as raised:
        hw.main(
            arguments,
            runner=cli.runner,
            io_test_runner=io_calls.append,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
    assert raised.value.code == 2
    assert f"the repository root given by {how}, {missing}, is not a directory" in (
        capsys.readouterr().err
    )
    assert cli.runner.calls == []
    assert io_calls == []
    assert not (cli.tmp / "no").exists(), "the missing path was not created"


def test_a_repository_root_that_is_a_file_is_a_usage_error(cli, capsys):
    a_file = cli.tmp / "a-file"
    a_file.write_text("x")
    with pytest.raises(SystemExit) as raised:
        hw.main(["--repo-root", str(a_file)], runner=cli.runner, stdout=io.StringIO())
    assert raised.value.code == 2
    assert "is not a directory" in capsys.readouterr().err


def test_help_lists_every_option():
    # argparse wraps the help to the terminal width (30 columns broke this test
    # before), so everything is compared with the line breaks taken out.
    text = " ".join(hw.build_parser().format_help().split())
    for option in (
        "--json PATH",
        "--markdown PATH",
        "--quiet",
        "--io-test",
        "--repo-root",
        "--timeout",
        "--expect-gpu",
        "--min-vram-gib",
        "--min-host-ram-gib",
        "--expect-arch",
        "--expect-distribution",
        "--no-require-wsl2",
        "--no-require-docker",
        "--expect-docker-platform",
        "--nominal-tolerance",
        "--memory-headroom-gib",
        "--per-trial-memory-gib",
    ):
        assert option in text, option
    assert "off by default" in text
    assert "(default: 'ubuntu')" in text
    assert "(default: 'Docker Desktop')" in text


# --------------------------------------------------------------------------
# The real entry points, without collecting anything
# --------------------------------------------------------------------------


def test_module_entry_point_help():
    completed = subprocess.run(
        [sys.executable, "-m", "cascadebench.hardware", "--help"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout.startswith("usage: python -m cascadebench.hardware")
    assert completed.stderr == ""


def test_module_entry_point_rejects_bad_arguments_before_collecting():
    completed = subprocess.run(
        [sys.executable, "-m", "cascadebench.hardware", "--per-trial-memory-gib", "0"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 2
    assert "0 is not positive" in completed.stderr
    assert completed.stdout == ""


def test_diagnose_script_is_an_executable_wrapper():
    script = REPO_ROOT / "scripts" / "diagnose.sh"
    assert script.is_file()
    assert os.access(script, os.X_OK), "scripts/diagnose.sh must be executable"
    text = script.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "\r" not in text
    assert "/env.sh" in text
    assert 'exec python -m cascadebench.hardware "$@"' in text


def test_diagnose_script_passes_arguments_through(tmp_path):
    script = REPO_ROOT / "scripts" / "diagnose.sh"
    # The wrapper puts the project virtualenv first when there is one; elsewhere
    # "python" must still be the interpreter that has this package.
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    environment = {**os.environ, "PATH": path}

    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(script), *arguments],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            cwd=tmp_path,
            env=environment,
        )

    completed = run("--help")
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith("usage: python -m cascadebench.hardware")

    completed = run("--timeout", "0")
    assert completed.returncode == 2, "the module's exit status is the wrapper's"
    assert "0 is not positive" in completed.stderr


def test_diagnose_script_works_through_a_symbolic_link(tmp_path):
    """Regression: called through a link, the wrapper looked for env.sh beside the link."""
    script = REPO_ROOT / "scripts" / "diagnose.sh"
    link = tmp_path / "bin" / "diagnose"
    link.parent.mkdir()
    link.symlink_to(script)
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])

    completed = subprocess.run(
        [str(link), "--timeout", "0"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PATH": path},
    )
    assert "No such file or directory" not in completed.stderr
    assert completed.returncode == 2
    assert "0 is not positive" in completed.stderr

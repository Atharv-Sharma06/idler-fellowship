"""Pure parsing functions of cascadebench.hardware, tested against fixture text."""

import json
import random

import pytest

from cascadebench import hardware as hw

GIB = 1 << 30
MIB = 1 << 20

# --------------------------------------------------------------------------
# decode_output
# --------------------------------------------------------------------------


def test_decode_output_empty():
    assert hw.decode_output(b"") == ""


def test_decode_output_normalises_carriage_returns():
    assert hw.decode_output(b"one\r\ntwo\rthree\n") == "one\ntwo\nthree\n"


def test_decode_output_reads_bomless_utf16_from_wsl_exe(captured_bytes):
    raw = captured_bytes("wsl_version.utf16le.bin")
    assert raw[:6] == b"W\x00S\x00L\x00", "fixture should be UTF-16LE without a BOM"

    text = hw.decode_output(raw)

    assert text.splitlines()[0] == "WSL version: 2.5.9.0"
    assert "\x00" not in text
    assert "\r" not in text


@pytest.mark.parametrize(
    ("encoding", "bom"),
    [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"), ("utf-8", b"\xef\xbb\xbf")],
)
def test_decode_output_honours_byte_order_marks(encoding, bom):
    assert (
        hw.decode_output(bom + "Gr\u00f6\u00dfe: 5 GB\r\n".encode(encoding))
        == "Gr\u00f6\u00dfe: 5 GB\n"
    )


def test_decode_output_reads_bomless_utf16_big_endian():
    assert (
        hw.decode_output("WSL version: 2.5.9.0\r\n".encode("utf-16-be")) == "WSL version: 2.5.9.0\n"
    )


def test_decode_output_reads_utf16_with_non_ascii_labels():
    # A localized wsl.exe: CJK labels and a full-width colon, ASCII digits.
    text = "WSL \u7248\u672c\uff1a 2.5.9.0\r\n\u6838\u5fc3\u7248\u672c\uff1a 6.6.87.2-1\r\n"
    assert hw.decode_output(text.encode("utf-16-le")) == text.replace("\r\n", "\n")


def test_decode_output_keeps_non_ascii_utf8():
    assert (
        hw.decode_output("Temp\u00e9rature: 39 \u00b0C\n".encode())
        == "Temp\u00e9rature: 39 \u00b0C\n"
    )


def test_decode_output_replaces_invalid_bytes_instead_of_raising():
    assert hw.decode_output(b"ok \xfa\xfb end") == "ok \ufffd\ufffd end"


def test_decode_output_does_not_mistake_a_stray_nul_for_utf16():
    assert hw.decode_output(b"abc\x00def\n") == "abcdef\n"


def test_decode_output_round_trips_random_utf16_text():
    rng = random.Random(20261205)
    alphabet = "abcXYZ019 .:-_/\\()[]%\u00e9\u00fc\u00df\u00b0"
    for _ in range(300):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(2, 60)))
        assert hw.decode_output(text.encode("utf-16-le")) == text
        assert hw.decode_output(text.encode("utf-8")) == text


# --------------------------------------------------------------------------
# PowerShell error streams
# --------------------------------------------------------------------------


def test_clixml_error_text_captured(captured):
    raw = captured("powershell_error.clixml.txt")
    assert raw.startswith("#< CLIXML\n"), "the fixture is the serialised stream PowerShell wrote"

    text = hw.clixml_error_text(raw)

    assert hw.first_line(text) == "Get-CimInstance : Invalid class"
    assert "FullyQualifiedErrorId : HRESULT 0x80041010" in text
    assert "Preparing modules for first use" not in text, "progress records are dropped"
    assert "_x000D_" not in text
    assert "\r" not in text
    assert "<S " not in text


def test_clixml_error_text_leaves_other_text_alone():
    assert hw.clixml_error_text("plain error\nsecond line\n") == "plain error\nsecond line\n"
    assert hw.clixml_error_text("") == ""


def test_clixml_error_text_with_only_progress_records_is_empty():
    stream = (
        '#< CLIXML\n<Objs Version="1.1.0.1"><Obj S="progress" RefId="0"><MS>'
        '<PR N="Record"><AV>Preparing modules for first use.</AV></PR></MS></Obj></Objs>'
    )
    assert hw.clixml_error_text(stream) == ""


def test_clixml_error_text_decodes_entities_and_escapes():
    stream = (
        '#< CLIXML\n<Objs><S S="Error">a &lt;b&gt; &amp; c_x000D__x000A_</S>'
        '<S S="Error">tab_x0009_end</S></Objs>'
    )
    assert hw.clixml_error_text(stream) == "a <b> & c\ntab\tend"


# --------------------------------------------------------------------------
# sizes, versions, JSON extraction
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8GB", 8 * GIB),
        ("48gb", 48 * GIB),
        ("512MB", 512 * MIB),
        ("4096", 4096),
        ("0", 0),
        ("1.5GB", 1610612736),
        (" 8 GB ", 8 * GIB),
        ("8G", 8 * GIB),
        ("16GiB", 16 * GIB),
        ("100KB", 102400),
        ("2TB", 2 << 40),
        ("100B", 100),
    ],
)
def test_parse_size_uses_binary_multiples(text, expected):
    assert hw.parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "GB", "eight", "-1GB", "8XB", "8GBB", "8 GB extra", "0x10"])
def test_parse_size_rejects_garbage(text):
    assert hw.parse_size(text) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0 bytes"),
        (1023, "1023 bytes"),
        (1024, "1.00 KiB"),
        (4096 * MIB, "4.00 GiB"),
        (33363726336, "31.07 GiB"),
        (2020010356736, "1881.28 GiB"),
    ],
)
def test_format_bytes(value, expected):
    assert hw.format_bytes(value) == expected


def test_format_bytes_digits():
    assert hw.format_bytes(979012452352, 1) == "911.8 GiB"


@pytest.mark.parametrize(
    ("seconds", "expected"), [(0, "never"), (1800, "30 min"), (180, "3 min"), (90, "90 s")]
)
def test_format_timeout(seconds, expected):
    assert hw.format_timeout(seconds) == expected


def test_parse_tool_version_on_captured_output(captured):
    assert hw.parse_tool_version(captured("uv_version.txt")) == "0.13.13"
    assert hw.parse_tool_version(captured("harbor_version.txt")) == "0.28.0"
    assert hw.parse_tool_version(captured("git_version.txt")) == "2.53.0"
    assert hw.parse_tool_version(captured("docker_compose_version.txt")) == "5.6.1"
    assert hw.parse_tool_version(captured("docker_buildx_version.txt")) == "0.38.1"
    assert hw.parse_tool_version(captured("wslinfo_wsl_version.txt")) == "2.5.9.0"


def test_parse_tool_version_can_keep_the_prefix_a_tool_prints(captured):
    compose = captured("docker_compose_version.txt")
    buildx = captured("docker_buildx_version.txt")
    assert hw.parse_tool_version(compose, keep_prefix=True) == "v5.6.1"
    assert hw.parse_tool_version(buildx, keep_prefix=True) == "v0.38.1"
    assert hw.parse_tool_version("5.6.1\n", keep_prefix=True) == "5.6.1"
    assert hw.parse_tool_version("rev1.2.3", keep_prefix=True) == "1.2.3"
    assert hw.parse_tool_version("no version", keep_prefix=True) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("git version 2.44.0.windows.1", "2.44.0.windows.1"),
        ("Docker Compose version v5.6.1", "5.6.1"),
        ("\n\n  Python 3.13.18\n", "3.13.18"),
        ("uv 0.9.0-rc.1 (abc 2026-01-01)", "0.9.0-rc.1"),
        ("", None),
        ("command not found", None),
        ("version 7", None),
        ("error: something broke\n1.2.3", None),
    ],
)
def test_parse_tool_version(text, expected):
    assert hw.parse_tool_version(text) == expected


def test_parse_json_object_ignores_noise_around_the_object():
    assert hw.parse_json_object('warning: x\n{"a": {"b": 1}}\n') == {"a": {"b": 1}}


@pytest.mark.parametrize(
    "text", ["", "no json here", "[1, 2]", '{"a": ', '{"a": 1} trailing }', "{]}"]
)
def test_parse_json_object_rejects_garbage(text):
    with pytest.raises(ValueError):
        hw.parse_json_object(text)


# --------------------------------------------------------------------------
# Linux view
# --------------------------------------------------------------------------


def test_parse_os_release_captured(captured):
    fields = hw.parse_os_release(captured("os_release.txt"))
    assert fields["PRETTY_NAME"] == "Ubuntu 26.04 LTS"
    assert fields["ID"] == "ubuntu"
    assert fields["VERSION_ID"] == "26.04"
    assert fields["VERSION"] == "26.04 LTS (Resolute Raccoon)"


def test_parse_os_release_quoting(synthetic):
    fields = hw.parse_os_release(synthetic("os_release_quoting.txt"))
    assert fields["NAME"] == "Fedora Linux"
    assert fields["VERSION"] == "43 (Workstation Edition)"
    assert fields["ID"] == "fedora"
    assert fields["PRETTY_NAME"] == 'Fedora Linux 43 "Workstation"'
    assert fields["EMPTY"] == ""
    assert fields["BROKEN"] == "unterminated"
    assert "not a key value line" not in fields


def test_parse_os_release_garbage_is_empty():
    assert hw.parse_os_release("\x00\x01 nothing useful\n\n") == {}


def test_parse_cpuinfo_captured(captured):
    summary = hw.parse_cpuinfo(captured("proc_cpuinfo.txt"))
    assert summary == hw.CpuSummary(model="Intel(R) Core(TM) Ultra 9 285K", logical_cpus=24)


def test_parse_cpuinfo_without_model_name(synthetic):
    assert hw.parse_cpuinfo(synthetic("proc_cpuinfo_aarch64.txt")) == hw.CpuSummary(None, 2)


def test_parse_cpuinfo_garbage():
    assert hw.parse_cpuinfo("not cpuinfo at all") == hw.CpuSummary(None, 0)


def test_parse_meminfo_captured(captured):
    values = hw.parse_meminfo(captured("proc_meminfo.txt"))
    assert values["MemTotal"] == 32581764 * 1024 == 33363726336
    assert values["MemAvailable"] == 30959628 * 1024
    assert values["SwapTotal"] == 8 * GIB
    assert values["SwapFree"] == 8 * GIB
    assert values["HugePages_Total"] == 0, "lines without a kB unit are plain counts"


def test_parse_meminfo_garbage():
    assert hw.parse_meminfo("MemTotal: lots\nrandom text\n") == {}


@pytest.mark.parametrize(
    ("kernel", "environ", "is_wsl", "is_wsl2"),
    [
        ("6.6.87.2-microsoft-standard-WSL2", {}, True, True),
        ("5.15.167.4-microsoft-standard-WSL2+", {}, True, True),
        ("4.19.128-microsoft-standard", {}, True, True),
        ("4.4.0-19041-Microsoft", {}, True, False),
        ("4.4.0-22621-Microsoft", {"WSL_DISTRO_NAME": "Ubuntu"}, True, False),
        ("6.14.0-37-generic", {}, False, False),
        ("6.1.21-custom", {"WSL_INTEROP": "/run/WSL/8_interop"}, True, True),
        ("6.1.21-custom", {"WSL_DISTRO_NAME": "Ubuntu"}, True, True),
        (None, {"WSL_DISTRO_NAME": "Ubuntu"}, True, None),
        (None, {}, None, None),
    ],
)
def test_detect_wsl(kernel, environ, is_wsl, is_wsl2):
    found_wsl, found_wsl2, evidence = hw.detect_wsl(kernel, environ)
    assert (found_wsl, found_wsl2) == (is_wsl, is_wsl2)
    assert evidence, "the decision always comes with its evidence"


# --------------------------------------------------------------------------
# df
# --------------------------------------------------------------------------


def test_parse_df_captured_repository(captured):
    assert hw.parse_df(captured("df_repository.txt")) == [
        hw.DfRow(
            device="/dev/sdd",
            filesystem_type="ext4",
            size_bytes=1055762868 * 1024,
            used_bytes=45992548 * 1024,
            free_bytes=956066848 * 1024,
            mount_point="/",
        )
    ]


def test_parse_df_device_name_with_spaces(captured):
    (row,) = hw.parse_df(captured("df_device_with_spaces.txt"))
    assert row.device == "C:\\Program Files\\Docker\\Docker\\resources"
    assert row.filesystem_type == "9p"
    assert row.size_bytes == 1972666364 * 1024 == 2020010356736
    assert row.mount_point == "/Docker/host"


def test_parse_df_reads_the_block_size_from_the_header(captured):
    (row,) = hw.parse_df(captured("df_byte_blocks.txt"))
    assert row.size_bytes == 1081101176832
    assert row.device == "/dev/sde"
    assert row.mount_point == "/mnt/docker-desktop-disk"


def test_parse_df_mount_point_with_spaces():
    text = (
        "Filesystem Type 1024-blocks Used Available Capacity Mounted on\n"
        "/dev/sdb1 ext4 100 40 60 40% /mnt/my disk\n"
        "tmpfs tmpfs 0 0 0 - /run/empty\n"
    )
    rows = hw.parse_df(text)
    assert [row.mount_point for row in rows] == ["/mnt/my disk", "/run/empty"]
    assert rows[0].free_bytes == 60 * 1024


def test_parse_df_full_table_from_docker_desktop(captured):
    text = captured("df_docker_desktop.txt")
    rows = hw.parse_df(text)
    assert len(rows) == len(text.splitlines()) - 1, "every line after the header parses"
    assert {row.filesystem_type for row in rows} >= {"ext4", "tmpfs", "overlay", "9p"}


@pytest.mark.parametrize("text", ["", "garbage\nmore garbage\n", "/dev/sda1 ext4 1 2 3 4% /\n"])
def test_parse_df_without_header_raises(text):
    with pytest.raises(ValueError, match="header"):
        hw.parse_df(text)


def test_parse_df_header_only_gives_no_rows():
    header = "Filesystem           Type       1024-blocks    Used Available Capacity Mounted on\n"
    assert hw.parse_df(header) == []


def test_select_docker_root_row_finds_the_data_disk(captured):
    rows = hw.parse_df(captured("df_docker_desktop.txt"))
    row = hw.select_docker_root_row(rows, "/var/lib/docker")
    assert row is not None
    assert row.device == "/dev/sde"
    assert row.mount_point == "/tmp/docker-desktop-root/var/lib"
    assert row.size_bytes == 1055762868 * 1024
    assert row.free_bytes == 980250988 * 1024


def test_select_docker_root_row_prefers_the_deepest_block_device_mount():
    def row(device: str, mount: str) -> hw.DfRow:
        return hw.DfRow(device, "ext4", 100, 10, 90, mount)

    rows = [
        row("overlay", "/prefix/var/lib/docker"),
        row("/dev/sdx", "/prefix/var"),
        row("/dev/sdy", "/prefix/var/lib"),
        row("/dev/sdz", "/prefix/var/lib/docker"),
    ]
    selected = hw.select_docker_root_row(rows, "/var/lib/docker")
    assert selected is not None
    assert selected.device == "/dev/sdz"
    assert hw.select_docker_root_row(rows[:3], "/var/lib/docker") == rows[2]
    assert hw.select_docker_root_row(rows[:2], "/var/lib/docker") == rows[1]


def test_select_docker_root_row_returns_none_without_a_match(captured):
    rows = hw.parse_df(captured("df_docker_desktop.txt"))
    assert hw.select_docker_root_row(rows, "/srv/containers/data") is None
    assert hw.select_docker_root_row([], "/var/lib/docker") is None


def test_select_docker_root_row_never_matches_the_bare_root():
    rows = [hw.DfRow("/dev/sdf", "ext4", 100, 10, 90, "/")]
    assert hw.select_docker_root_row(rows, "/var/lib/docker") is None


# --------------------------------------------------------------------------
# nvidia-smi
# --------------------------------------------------------------------------


def test_parse_nvidia_smi_query_captured(captured):
    (gpu,) = hw.parse_nvidia_smi_query(captured("nvidia_smi_query.csv"))
    assert gpu.index == 0
    assert gpu.name == "NVIDIA GeForce RTX 5090"
    assert gpu.driver_version == "621.24"
    assert gpu.memory_total_mib == 32607
    assert gpu.memory_used_mib == 1961
    assert gpu.temperature_c == pytest.approx(38.9)
    assert gpu.utilization_percent == 0
    assert gpu.unavailable == {}


def test_parse_nvidia_smi_query_marks_unreadable_values(synthetic):
    first, second = hw.parse_nvidia_smi_query(synthetic("nvidia_smi_query_two_gpus.csv"))
    assert (first.index, first.memory_total_mib, first.temperature_c) == (0, 49140, 41)
    assert second.index == 1
    assert second.memory_total_mib == 49140
    assert second.memory_used_mib is None
    assert second.temperature_c is None
    assert second.utilization_percent is None
    assert second.unavailable == {
        "memory_used_mib": "nvidia-smi reported [N/A]",
        "temperature_c": "nvidia-smi reported [N/A]",
        "utilization_percent": "nvidia-smi reported [Not Supported]",
    }


def test_parse_nvidia_smi_query_empty_output_lists_nothing():
    assert hw.parse_nvidia_smi_query("\n\n") == []


@pytest.mark.parametrize("index", ["²", "①", "[N/A]", "-1", "0x0"])
def test_parse_nvidia_smi_query_index_that_is_not_a_plain_number(index):
    """Regression: str.isdigit() is true for "²", and int("²") raised an unrelated error."""
    (gpu,) = hw.parse_nvidia_smi_query(
        f"{index}, NVIDIA GeForce RTX 5090, 621.24, 32607, 1961, 38.90, 0\n"
    )
    assert gpu.index is None
    assert gpu.unavailable == {"index": f"nvidia-smi reported {index}"}
    assert gpu.memory_total_mib == 32607, "the rest of the line is still read"


@pytest.mark.parametrize(
    "text",
    [
        "No devices were found\n",
        "0, NVIDIA GeForce RTX 5090, 621.24\n",
        "0, NVIDIA GeForce RTX 5090, 621.24, 32607, 1961, 38.90, 0, extra\n",
    ],
)
def test_parse_nvidia_smi_query_wrong_shape_raises(text):
    with pytest.raises(ValueError, match="columns"):
        hw.parse_nvidia_smi_query(text)


def test_parse_nvidia_smi_version_captured(captured):
    assert hw.parse_nvidia_smi_version(captured("nvidia_smi_version.txt")) == {
        "nvidia_smi": "620.73.02",
        "nvml": "620.73",
        "driver": "621.24",
        "cuda": "13.5",
    }


def test_parse_nvidia_smi_version_legacy_layout(synthetic):
    assert hw.parse_nvidia_smi_version(synthetic("nvidia_smi_version_legacy.txt")) == {
        "nvidia_smi": "550.54.14",
        "nvml": "550.54",
        "driver": "550.54.14",
        "cuda": "12.4",
    }


def test_parse_nvidia_smi_version_garbage():
    assert hw.parse_nvidia_smi_version("Invalid combination of input arguments.\n") == {}
    assert hw.parse_nvidia_smi_version("") == {}


# --------------------------------------------------------------------------
# docker
# --------------------------------------------------------------------------


def test_parse_docker_info_captured(captured):
    info = hw.parse_docker_info(captured("docker_info.json"))
    assert info.available
    assert info.server_reachable is True
    assert info.client_version == "29.9.2"
    assert info.server_version == "29.9.2"
    assert info.operating_system == "Docker Desktop"
    assert info.kernel_version == "6.6.87.2-microsoft-standard-WSL2"
    assert info.architecture == "x86_64"
    assert info.cpus == 24
    assert info.memory_bytes == 33363726336
    assert info.storage_driver == "overlayfs"
    assert info.runtimes == ["io.containerd.runc.v2", "nvidia", "runc"]
    assert info.default_runtime == "runc"
    assert info.cgroup_version == "2"
    assert info.root_dir == "/var/lib/docker"
    assert info.compose_version == "v5.6.1"
    assert info.buildx_version == "v0.38.1"
    assert (info.images, info.containers) == (6, 1)
    assert (info.containers_running, info.containers_paused, info.containers_stopped) == (1, 0, 0)
    # The platform name comes from "docker version", which this parser does not see.
    assert set(info.unavailable) == {"platform_name"}


def test_parse_docker_info_daemon_down_reports_no_zeros(captured):
    info = hw.parse_docker_info(
        captured("docker_info_daemon_down.json"), captured("docker_info_daemon_down.stderr.txt")
    )
    assert info.available, "the client still answered"
    assert info.server_reachable is False
    assert info.client_version == "29.9.2"
    assert info.compose_version == "v5.6.1"
    for name in ("server_version", "cpus", "memory_bytes", "images", "containers", "root_dir"):
        assert getattr(info, name) is None, name
        assert info.unavailable[name].startswith("Docker daemon not reachable: failed to connect")
    assert info.runtimes == []
    assert "not reachable" in info.unavailable["runtimes"]


def test_parse_docker_info_uses_server_errors_when_present(captured):
    document = json.loads(captured("docker_info_daemon_down.json"))
    document["ServerErrors"] = [
        "Cannot connect to the Docker daemon at unix:///var/run/docker.sock."
    ]
    info = hw.parse_docker_info(json.dumps(document))
    assert info.unavailable["server_version"] == (
        "Docker daemon not reachable: Cannot connect to the Docker daemon "
        "at unix:///var/run/docker.sock."
    )


def test_parse_docker_info_without_any_error_text(captured):
    info = hw.parse_docker_info(captured("docker_info_daemon_down.json"))
    assert info.unavailable["cpus"] == "Docker daemon not reachable: the daemon did not answer"


def test_parse_docker_info_tolerates_missing_sections():
    info = hw.parse_docker_info('{"ServerVersion": "29.9.2", "NCPU": "24"}')
    assert info.server_version == "29.9.2"
    assert info.cpus == 24
    assert info.client_version is None
    assert info.memory_bytes is None
    assert info.unavailable["memory_bytes"] == "docker info did not report it"
    assert info.unavailable["runtimes"] == "docker info lists no runtimes"
    assert info.unavailable["compose_version"] == "docker info lists no compose plugin"


@pytest.mark.parametrize("text", ["", "Cannot connect to the Docker daemon", "[]"])
def test_parse_docker_info_garbage_raises(text):
    with pytest.raises(ValueError):
        hw.parse_docker_info(text)


def test_parse_docker_version_captured(captured):
    assert hw.parse_docker_version(captured("docker_version.json")) == {
        "client_version": "29.9.2",
        "server_version": "29.9.2",
        "platform_name": "Docker Desktop 4.97.0 (244584)",
    }


def test_parse_docker_version_daemon_down(captured):
    assert hw.parse_docker_version(captured("docker_version_daemon_down.json")) == {
        "client_version": "29.9.2"
    }


def test_parse_docker_version_garbage_raises():
    with pytest.raises(ValueError):
        hw.parse_docker_version("docker: command output that is not JSON")


# --------------------------------------------------------------------------
# Windows host pieces
# --------------------------------------------------------------------------


def test_parse_wsl_version_captured(captured):
    assert hw.parse_wsl_version(captured("wsl_version.utf16le.bin")) == {
        "wsl": "2.5.9.0",
        "kernel": "6.6.87.2-1",
        "wslg": "1.0.66",
        "windows": "10.0.26300.10075",
    }


def test_parse_wsl_version_falls_back_to_the_first_line_for_other_languages():
    text = "\u7248\u672c\uff1a 2.5.9.0\n\u6838\u5fc3\u7248\u672c\uff1a 6.6.87.2-1\n"
    assert hw.parse_wsl_version(text) == {"wsl": "2.5.9.0"}


def test_parse_wsl_version_does_not_take_wslg_for_wsl():
    assert hw.parse_wsl_version("WSLg version: 1.0.66\n") == {"wslg": "1.0.66"}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Invalid command line option: --version\nUsage: wsl.exe [Argument]\n",
        "WSL version: unknown\n",
    ],
)
def test_parse_wsl_version_without_a_version(text):
    assert hw.parse_wsl_version(text) == {}


def _power_text(captured, key: str) -> str:
    return json.loads(captured("windows_host.json"))[key]["value"]["text"]


def test_parse_powercfg_captured_never(captured):
    assert hw.parse_powercfg_ac_seconds(_power_text(captured, "sleep_ac")) == 0
    assert hw.parse_powercfg_ac_seconds(_power_text(captured, "hibernate_ac")) == 0


def test_parse_powercfg_reads_the_ac_line_not_the_dc_line(captured):
    text = _power_text(captured, "sleep_ac")
    assert "Current DC Power Setting Index: 0x000000b4" in text
    changed = text.replace(
        "Current AC Power Setting Index: 0x00000000", "Current AC Power Setting Index: 0x00000708"
    )
    assert hw.parse_powercfg_ac_seconds(changed) == 1800


def test_parse_powercfg_converts_minutes(captured):
    text = _power_text(captured, "sleep_ac").replace("units: Seconds", "units: Minutes")
    text = text.replace("Index: 0x00000000", "Index: 0x0000001e", 1)
    assert hw.parse_powercfg_ac_seconds(text) == 1800


@pytest.mark.parametrize(
    "text",
    [
        "",
        'powercfg.exe : Invalid Parameters -- try "/?" for help\n',
        "Index der aktuellen Wechselstromeinstellung: 0x00000000\n",
        "Possible Settings units: Fortnights\nCurrent AC Power Setting Index: 0x00000001\n",
    ],
)
def test_parse_powercfg_without_a_usable_ac_line(text):
    assert hw.parse_powercfg_ac_seconds(text) is None


def test_parse_windows_host_captured(captured):
    host = hw.parse_windows_host(json.loads(captured("windows_host.json")))
    assert host.available
    assert host.edition == "Microsoft Windows 11 Home"
    assert (host.version, host.build, host.update_revision) == ("10.0.26300", "26300", 10075)
    assert host.display_version == "26H2"
    assert host.os_architecture == "64-bit"
    assert (host.system_manufacturer, host.system_model) == (
        "Alienware",
        "Alienware Area-51 AAT2250",
    )
    assert host.cpu_name == "Intel(R) Core(TM) Ultra 9 285K"
    assert (host.cpu_sockets, host.cpu_cores, host.cpu_logical_processors) == (1, 24, 24)
    assert host.memory_usable_bytes == 68135153664
    assert host.memory_installed_bytes == 64 * GIB
    assert host.memory_modules == [
        hw.MemoryModule(
            slot=slot,
            capacity_bytes=32 * GIB,
            memory_type="DDR5",
            speed=6400,
            configured_speed=6400,
        )
        for slot in ("DIMM1", "DIMM2")
    ]
    assert host.physical_disks == [
        hw.PhysicalDisk(
            model="PC811 SK hynix 2048GB",
            media_type="SSD",
            bus_type="NVMe",
            size_bytes=2048408248320,
        )
    ]
    assert (host.system_drive, host.system_drive_filesystem) == ("C:", "NTFS")
    assert host.system_drive_size_bytes == 2020010356736
    assert host.system_drive_free_bytes == 773828182016
    assert host.pagefile_path == "C:\\pagefile.sys"
    assert host.pagefile_allocated_bytes == 4 * GIB
    assert host.pagefile_system_managed is True
    assert (host.sleep_ac_timeout_s, host.hibernate_ac_timeout_s) == (0, 0)
    # The WSL version comes from wsl.exe, which this parser does not see.
    assert set(host.unavailable) == {"wsl_version", "wsl_kernel_version"}


def test_parse_windows_host_arrays_and_named_enums(captured):
    document = json.loads(captured("windows_host.json"))
    cpu = document["cpu"]["value"]
    document["cpu"]["value"] = [cpu, dict(cpu)]
    disk = document["physical_disks"]["value"]
    document["physical_disks"]["value"] = [
        {**disk, "MediaType": "SSD", "BusType": "NVMe"},
        {
            "FriendlyName": "WDC WD40EFRX",
            "Model": None,
            "MediaType": 3,
            "BusType": 11,
            "Size": 4000787030016,
        },
        {"FriendlyName": "Mystery", "MediaType": 99, "BusType": 42, "Size": None},
    ]
    host = hw.parse_windows_host(document)
    assert host.cpu_name == "Intel(R) Core(TM) Ultra 9 285K"
    assert (host.cpu_sockets, host.cpu_cores, host.cpu_logical_processors) == (2, 48, 48)
    assert [(d.model, d.media_type, d.bus_type) for d in host.physical_disks] == [
        ("PC811 SK hynix 2048GB", "SSD", "NVMe"),
        ("WDC WD40EFRX", "HDD", "SATA"),
        ("Mystery", "media type code 99", "bus type code 42"),
    ]


def test_parse_windows_host_failed_sections_carry_their_reason(captured):
    document = json.loads(captured("windows_host.json"))
    document["memory_modules"] = {"ok": False, "error": "Access denied "}
    document["computer"] = {"ok": False, "error": "Invalid class"}
    del document["cpu"]
    document["sleep_ac"]["value"] = {
        "exit_code": 1,
        "text": 'powercfg.exe : Invalid Parameters -- try "/?" for help\r\nAt line:1 char:67\r\n',
    }
    host = hw.parse_windows_host(document)
    assert host.edition == "Microsoft Windows 11 Home", "healthy sections still come through"
    assert host.memory_modules == []
    assert host.unavailable["memory_modules"] == "Access denied"
    assert host.unavailable["memory_installed_bytes"] == "Access denied"
    assert host.unavailable["memory_usable_bytes"] == "Invalid class"
    assert (
        host.unavailable["cpu_name"] == "probe section 'cpu' is missing from the PowerShell output"
    )
    assert host.sleep_ac_timeout_s is None
    assert host.unavailable["sleep_ac_timeout_s"] == (
        "powercfg reported no AC setting (exit status 1): "
        'powercfg.exe : Invalid Parameters -- try "/?" for help'
    )
    assert host.hibernate_ac_timeout_s == 0


def test_parse_windows_host_without_a_page_file(captured):
    document = json.loads(captured("windows_host.json"))
    document["pagefiles"]["value"] = None
    host = hw.parse_windows_host(document)
    assert host.pagefile_allocated_bytes == 0
    assert host.pagefile_path is None
    assert host.unavailable["pagefile_path"] == "not applicable: no page file is in use"


def test_parse_windows_host_system_drive_not_listed(captured):
    document = json.loads(captured("windows_host.json"))
    document["system_drive"]["value"] = "D:"
    host = hw.parse_windows_host(document)
    assert host.system_drive == "D:"
    assert host.system_drive_size_bytes is None
    assert host.unavailable["system_drive_free_bytes"] == "Win32_LogicalDisk has no fixed drive D:"


def test_parse_windows_host_module_without_capacity_gives_no_total(captured):
    document = json.loads(captured("windows_host.json"))
    document["memory_modules"]["value"][1]["Capacity"] = None
    host = hw.parse_windows_host(document)
    assert len(host.memory_modules) == 2
    assert host.memory_installed_bytes is None
    assert (
        host.unavailable["memory_installed_bytes"] == "a memory module did not report its capacity"
    )


def test_parse_windows_host_empty_document_explains_every_field():
    host = hw.parse_windows_host({})
    value_fields = set(hw.WindowsHostInfo.model_fields) - {"available", "reason", "unavailable"}
    assert set(host.unavailable) == value_fields
    assert all(reason for reason in host.unavailable.values())
    assert host.unavailable["edition"] == "probe section 'os' is missing from the PowerShell output"


# --------------------------------------------------------------------------
# .wslconfig and virtual disks
# --------------------------------------------------------------------------


def test_parse_wslconfig_with_limits(synthetic):
    config = hw.parse_wslconfig(synthetic("wslconfig_with_limits.ini"))
    assert config.memory == "48GB"
    assert config.memory_bytes == 48 * GIB
    assert config.processors == 16, "keys are case-insensitive and inline comments are dropped"
    assert config.swap == "0"
    assert config.swap_bytes == 0
    assert config.settings == {
        "memory": "48GB",
        "processors": "16",
        "swap": "0",
        "kernelcommandline": "cgroup_no_v1=all",
        "localhostforwarding": "true",
    }, "only the [wsl2] section is read"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# only a comment\n",
        "[experimental]\nmemory=4GB\n",
        "memory=4GB\n",
        "\x00\x01\x02 garbage ][",
    ],
)
def test_parse_wslconfig_without_wsl2_settings(text):
    config = hw.parse_wslconfig(text)
    assert config == hw.WslConfig()


def test_parse_wslconfig_bom_and_crlf():
    config = hw.parse_wslconfig("\ufeff[WSL2]\r\nmemory = 8GB\r\nswap=2GB\r\n")
    assert (config.memory_bytes, config.swap_bytes, config.processors) == (8 * GIB, 2 * GIB, None)


def test_parse_wslconfig_unparseable_values_are_kept_as_text_only():
    config = hw.parse_wslconfig("[wsl2]\nmemory=lots\nprocessors=many\n")
    assert config.memory == "lots"
    assert config.memory_bytes is None
    assert config.processors is None
    assert config.settings == {"memory": "lots", "processors": "many"}


@pytest.mark.parametrize("digits", ["\u00b2", "\u2460", "1\u00b2", "\u0663", "\uff18", "-4", "4.0"])
def test_parse_wslconfig_never_raises_on_odd_digits(digits):
    """Regression: str.isdigit() is true for "²", which int() cannot convert.

    Superscripts, circled numbers and digits of other scripts are not a
    processor count WSL would read; they are kept as text, like any other value
    that is not a plain number.
    """
    config = hw.parse_wslconfig(f"[wsl2]\nprocessors={digits}\n")
    assert config.processors is None
    assert config.settings == {"processors": digits}


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("\\\\wsl.localhost\\Ubuntu\\\n", "Ubuntu"),
        ("\\\\wsl.localhost\\Ubuntu-24.04\\", "Ubuntu-24.04"),
        ("\\\\wsl$\\Debian\\\n", "Debian"),
        ("\\\\WSL.LOCALHOST\\My Distro\n", "My Distro"),
        ("\n\\\\wsl.localhost\\Ubuntu\\\nmore\n", "Ubuntu"),
    ],
)
def test_parse_wslpath_root(text, name):
    assert hw.parse_wslpath_root(text) == name


@pytest.mark.parametrize(
    "text",
    [
        "",
        "C:\\Users\\user\n",
        "\\\\wsl.localhost\\\n",
        "\\\\wsl.localhost\\Ubuntu\\home\n",
        "\\\\server\\share\\\n",
        "wslpath: /: Invalid argument\n",
    ],
)
def test_parse_wslpath_root_rejects_anything_else(text):
    assert hw.parse_wslpath_root(text) is None


def test_parse_virtual_disks_captured(captured):
    disks = hw.parse_virtual_disks(json.loads(captured("virtual_disks.json")))
    assert disks.distributions == {
        "Ubuntu": hw.VirtualDisk(
            "C:\\Users\\user\\AppData\\Local\\wsl\\{00000000-0000-0000-0000-000000000000}\\ext4.vhdx",
            48483008512,
        ),
        "docker-desktop": hw.VirtualDisk(
            "C:\\Users\\user\\AppData\\Local\\Docker\\wsl\\main\\ext4.vhdx", 109051904
        ),
    }
    assert disks.docker_data == hw.VirtualDisk(
        "C:\\Users\\user\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx", 24656216064
    )
    assert disks.drive_free_bytes == {"C:": 773827764224}
    assert (disks.distributions_error, disks.docker_data_error, disks.drives_error) == ("", "", "")


def test_parse_virtual_disks_failed_sections():
    disks = hw.parse_virtual_disks(
        {
            "distributions": {"ok": False, "error": "Cannot find path 'HKCU:\\...\\Lxss'"},
            "docker_data": {
                "ok": True,
                "value": {"vhd_path": "C:\\x\\docker_data.vhdx", "vhd_bytes": None},
            },
        }
    )
    assert disks.distributions == {}
    assert disks.distributions_error == "Cannot find path 'HKCU:\\...\\Lxss'"
    assert disks.docker_data == hw.VirtualDisk("C:\\x\\docker_data.vhdx", None)
    assert disks.drive_free_bytes == {}
    assert "logical_disks" in disks.drives_error


# --------------------------------------------------------------------------
# concurrency bound and the model invariant
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("memory_gib", "headroom_gib", "per_trial_gib", "expected"),
    [
        (31.07, 8, 4, 5),
        (31.07, 8, 2, 11),
        (31.07, 0, 4, 7),
        (64, 8, 4, 14),
        (12, 8, 4, 1),
        (11.99, 8, 4, 0),
        (4, 8, 4, 0),
    ],
)
def test_max_concurrent_trials(memory_gib, headroom_gib, per_trial_gib, expected):
    result = hw.max_concurrent_trials(
        int(memory_gib * GIB), int(headroom_gib * GIB), int(per_trial_gib * GIB)
    )
    assert result == expected


@pytest.mark.parametrize("per_trial", [0, -1])
def test_max_concurrent_trials_needs_a_positive_trial_size(per_trial):
    with pytest.raises(ValueError, match="positive"):
        hw.max_concurrent_trials(GIB, 0, per_trial)


def test_max_concurrent_trials_is_the_largest_count_that_fits():
    rng = random.Random(7)
    for _ in range(500):
        memory = rng.randrange(0, 256 * GIB)
        headroom = rng.randrange(0, 64 * GIB)
        per_trial = rng.randrange(1, 32 * GIB)
        count = hw.max_concurrent_trials(memory, headroom, per_trial)
        assert count >= 0
        assert headroom + count * per_trial <= max(memory, headroom)
        if memory >= headroom:
            assert headroom + (count + 1) * per_trial > memory
        assert hw.max_concurrent_trials(memory + per_trial, headroom, per_trial) >= count


AREAS = [
    hw.LinuxInfo,
    hw.WindowsHostInfo,
    hw.WslLimitsInfo,
    hw.FilesystemUsage,
    hw.GpuDevice,
    hw.GpuInfo,
    hw.DockerInfo,
    hw.ToolsInfo,
    hw.IoTestResult,
]


@pytest.mark.parametrize("model", AREAS, ids=lambda model: model.__name__)
def test_every_missing_value_has_a_reason(model):
    value_fields = set(model.model_fields) - {"available", "reason", "unavailable"}

    empty = model()
    assert set(empty.unavailable) == value_fields
    assert set(empty.unavailable.values()) == {"not reported"}

    failed = model(available=False, reason="tool: command not found")
    assert set(failed.unavailable) == value_fields
    assert set(failed.unavailable.values()) == {"tool: command not found"}


def test_a_reason_given_for_a_field_is_kept_and_dropped_once_there_is_a_value():
    info = hw.ToolsInfo(uv="0.13.13", unavailable={"git": "git: command not found", "uv": "stale"})
    assert info.unavailable["git"] == "git: command not found"
    assert "uv" not in info.unavailable
    assert info.unavailable["harbor"] == "not reported"


def test_gaps_skip_not_applicable_values_and_recurse():
    usage = hw.FilesystemUsage(
        path="/repo",
        measured_in="this Linux system",
        device="/dev/sda1",
        filesystem_type="ext4",
        size_bytes=10,
        used_bytes=1,
        free_bytes=9,
        mount_point="/",
        unavailable={
            "host_file": "not applicable: not running under WSL 2",
            "host_file_bytes": "not applicable: not running under WSL 2",
            "host_drive": "not applicable: not running under WSL 2",
            "host_drive_free_bytes": "powershell.exe: command not found",
        },
    )
    disks = hw.DisksInfo(
        repository=usage, docker_data_root=hw.FilesystemUsage(available=False, reason="x")
    )
    assert disks.gaps("disks") == {
        "disks.repository.host_drive_free_bytes": "powershell.exe: command not found",
        "disks.docker_data_root": "x",
    }
    not_applicable = hw.WindowsHostInfo(
        available=False, reason="not applicable: not running under WSL"
    )
    assert not_applicable.gaps("windows") == {}
    gpus = hw.GpuInfo(
        gpus=[
            hw.GpuDevice(
                index=0, name="A", unavailable={"temperature_c": "nvidia-smi reported [N/A]"}
            )
        ],
        nvidia_smi_version="1.2",
        nvml_version="1.2",
        cuda_version="12.4",
    )
    assert "gpu.gpus[0].temperature_c" in gpus.gaps("gpu")

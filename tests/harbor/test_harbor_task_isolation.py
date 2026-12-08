"""``task_network_isolated``: the ``main`` service has no network, and so has everything beside it.

The function decides whether the agent's container can reach the network (the runner warns about a
host-side condition on a task that is not isolated, and records the answer in the run's layout).  It
used to say yes when *any* service of any Compose file had ``network_mode: none``: a task whose
``main`` service was open and whose helper was closed counted as isolated (independent review
finding I05).  It now judges the ``main`` service, requires every other service to be isolated as
well, merges the files the way Harbor hands them to ``docker compose``, and counts everything it
cannot judge as not isolated.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cascadebench.harbor import task_network_isolated

ISOLATED = "services:\n  main:\n    network_mode: none\n"
#: The framework's overlay (docs/ISOLATION.md): the network and the resource limits.
FRAMEWORK = """\
services:
  main:
    network_mode: none
    pids_limit: 1024
    ulimits:
      nofile:
        soft: 65536
        hard: 65536
    memswap_limit: 1g
"""


def task(tmp_path: Path, compose: str | None, *, name: str = "docker-compose.yaml") -> Path:
    root = tmp_path / "task"
    (root / "environment").mkdir(parents=True, exist_ok=True)
    if compose is not None:
        (root / "environment" / name).write_text(compose)
    return root


def overlay(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "overlay.yaml"
    path.write_text(text)
    return path


def services(**definitions: str) -> str:
    """A Compose file; each keyword is a service, its value the body (``""`` for none)."""
    lines = ["services:"]
    for name, body in definitions.items():
        lines.append(f"  {name}:" + (f" {body}" if body.startswith("{") or not body else ""))
        if body and not body.startswith("{"):
            lines.extend(f"    {line}" for line in body.splitlines())
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------- the main service


def test_the_framework_overlay_is_isolated(tmp_path: Path) -> None:
    assert task_network_isolated(task(tmp_path, FRAMEWORK))
    assert task_network_isolated(task(tmp_path, ISOLATED))


def test_an_isolated_helper_beside_an_open_main_service_is_not_isolation(tmp_path: Path) -> None:
    """The reviewer's case: the old check found the helper's ``none`` and said yes."""
    compose = "services:\n  main:\n    image: fixture\n  auxiliary:\n    image: fixture\n"
    compose += "    network_mode: none\n"
    assert not task_network_isolated(task(tmp_path, compose))


@pytest.mark.parametrize(
    "main",
    [
        "{}",  # nothing said: Harbor's own definition of main has a network
        "network_mode: bridge",
        "network_mode: host",
        "network_mode: service:other",
        "network_mode: container:somebody",
        "network_mode: None",  # not the word Compose knows
        'network_mode: "none "',
        "networks: [default]",
        "extends:\n  file: base.yaml\n  service: main",  # may bring one, cannot be seen
    ],
)
def test_main_without_network_mode_none_is_not_isolated(tmp_path: Path, main: str) -> None:
    assert not task_network_isolated(task(tmp_path, services(main=main)))


def test_a_file_without_a_main_service_is_not_isolated(tmp_path: Path) -> None:
    only_helper = services(helper="network_mode: none")
    assert not task_network_isolated(task(tmp_path, only_helper))
    assert not task_network_isolated(task(tmp_path, "services: {}\n"))
    assert not task_network_isolated(task(tmp_path, "version: '3'\n"))
    assert not task_network_isolated(task(tmp_path, ""))
    assert not task_network_isolated(task(tmp_path, None))  # no Compose file at all


# --------------------------------------------------------------------- the services beside it


@pytest.mark.parametrize(
    "helper",
    ["network_mode: none", "network_mode: service:main"],
)
def test_helpers_that_are_isolated_or_share_the_main_namespace_keep_the_task_isolated(
    tmp_path: Path, helper: str
) -> None:
    assert task_network_isolated(task(tmp_path, services(main="network_mode: none", helper=helper)))


@pytest.mark.parametrize(
    "helper",
    [
        "image: fixture",  # a network of its own
        "{}",
        "network_mode: bridge",
        "network_mode: host",
        "network_mode: service:elsewhere",  # another service's namespace, not main's
        "network_mode: container:main",
        "networks: [default]",
        "extends:\n  file: base.yaml\n  service: db",
    ],
)
def test_a_helper_with_a_network_of_its_own_makes_the_task_not_isolated(
    tmp_path: Path, helper: str
) -> None:
    compose = services(main="network_mode: none", helper=helper)
    assert not task_network_isolated(task(tmp_path, compose))


def test_one_open_helper_among_several_closed_ones_is_enough_to_open_the_task(
    tmp_path: Path,
) -> None:
    compose = services(
        main="network_mode: none",
        a="network_mode: none",
        b="network_mode: service:main",
        c="image: fixture",
    )
    assert not task_network_isolated(task(tmp_path, compose))


# --------------------------------------------------------------------- two files, merged in order


def test_the_overlay_can_isolate_a_task_that_is_open(tmp_path: Path) -> None:
    root = task(tmp_path, services(main="{}"))
    assert not task_network_isolated(root)
    assert task_network_isolated(root, overlay(tmp_path, ISOLATED))


def test_the_overlay_can_open_a_task_that_is_isolated_and_the_later_file_wins(
    tmp_path: Path,
) -> None:
    root = task(tmp_path, ISOLATED)
    assert not task_network_isolated(root, overlay(tmp_path, services(main="network_mode: host")))
    assert task_network_isolated(root, overlay(tmp_path, services(main="{}")))  # says nothing
    assert task_network_isolated(root, overlay(tmp_path, services(main="network_mode: none")))


def test_a_helper_added_by_the_overlay_counts_as_much_as_one_of_the_task(tmp_path: Path) -> None:
    root = task(tmp_path, ISOLATED)
    assert not task_network_isolated(root, overlay(tmp_path, services(helper="image: fixture")))
    assert task_network_isolated(
        root, overlay(tmp_path, services(helper="network_mode: service:main"))
    )
    # and the overlay may close a helper that the task left open
    open_helper = services(main="network_mode: none", helper="image: fixture")
    assert not task_network_isolated(task(tmp_path, open_helper))
    assert task_network_isolated(
        task(tmp_path, open_helper), overlay(tmp_path, services(helper="network_mode: none"))
    )


def test_an_overlay_that_has_only_the_main_service_of_a_task_without_a_file_isolates_it(
    tmp_path: Path,
) -> None:
    assert task_network_isolated(task(tmp_path, None), overlay(tmp_path, ISOLATED))


# ------------------------------------------------------------------ what cannot be judged is open


def test_a_file_that_cannot_be_read_or_parsed_is_not_isolated_wherever_it_sits(
    tmp_path: Path,
) -> None:
    broken = "services: [unclosed"
    assert not task_network_isolated(task(tmp_path, broken))
    # a broken overlay could override what the task says, so it opens a task that says "none"
    assert not task_network_isolated(task(tmp_path, ISOLATED), overlay(tmp_path, broken))
    # and a broken task file cannot be rescued by a sound overlay: it is part of what runs
    assert not task_network_isolated(task(tmp_path, broken), overlay(tmp_path, ISOLATED))
    assert not task_network_isolated(task(tmp_path, ISOLATED), tmp_path / "no-such-overlay.yaml")
    assert not task_network_isolated(tmp_path / "missing")
    for text in (
        "[1, 2]",
        "services: [main]",
        "services:\n  main: running\n",
        "services:\n  1: {}",
    ):
        assert not task_network_isolated(task(tmp_path, text)), text


def test_an_include_hides_services_that_cannot_be_seen(tmp_path: Path) -> None:
    compose = "include:\n  - other.yaml\n" + ISOLATED
    assert not task_network_isolated(task(tmp_path, compose))


def test_only_the_file_name_harbor_reads_counts(tmp_path: Path) -> None:
    """Harbor 0.28.0 reads ``environment/docker-compose.yaml`` and no other name."""
    for name in ("compose.yaml", "compose.yml", "docker-compose.yml"):
        assert not task_network_isolated(task(tmp_path, ISOLATED, name=name)), name
    root = task(tmp_path, services(main="{}"))
    (root / "environment" / "compose.yaml").write_text(ISOLATED)
    assert not task_network_isolated(root)  # the file Harbor ignores does not make it isolated


# ------------------------------------------------------------------------------- YAML features


def test_anchors_and_merge_keys_are_resolved(tmp_path: Path) -> None:
    compose = (
        "x-closed: &closed\n  network_mode: none\n"
        "services:\n  main:\n    <<: *closed\n  helper:\n    <<: *closed\n    image: fixture\n"
    )
    assert task_network_isolated(task(tmp_path, compose))
    open_helper = compose.replace("  helper:\n    <<: *closed\n", "  helper:\n")
    assert not task_network_isolated(task(tmp_path, open_helper))

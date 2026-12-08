"""Package installs in a Dockerfile, and whether each is pinned to a version (gate B08).

An image pinned by digest still drifts when ``apt-get install tmux`` takes today's version, so the
environment gate reads every ``RUN`` install.  The reading fails closed: a variable, a wildcard, a
requirements file and an install command it does not know are all "not pinned".
"""

from __future__ import annotations

import pytest

from cascadebench.validation.packages import installs_in, pinned_apt_packages

HEAD = "FROM python:3.13-slim-bookworm@sha256:" + "a" * 64 + "\n"


def only(run: str):
    found = installs_in(HEAD + run + "\n")
    assert len(found) == 1, found
    return found[0]


def test_the_houses_own_install_line_is_pinned() -> None:
    install = only(
        "RUN apt-get update \\\n"
        "    && apt-get install -y --no-install-recommends tmux=3.3a-3 \\\n"
        "    && rm -rf /var/lib/apt/lists/*"
    )
    assert install.manager == "apt" and not install.unpinned
    assert [(p.name, p.version) for p in install.packages] == [("tmux", "3.3a-3")]
    assert pinned_apt_packages(HEAD + "RUN apt-get install -y tmux=3.3a-3 curl=7.88.1-10\n") == {
        "tmux": "3.3a-3",
        "curl": "7.88.1-10",
    }


@pytest.mark.parametrize(
    ("run", "reason"),
    [
        ("RUN apt-get install -y tmux", "no version"),
        ("RUN apt-get install -y tmux=3.3a-3 curl", "curl: no version"),
        ("RUN apt install -y tmux/bookworm", "pinned to a release only"),
        ("RUN apt-get install -y tmux=3.*", "variable or a wildcard"),
        ("RUN apt-get install -y $PACKAGES", "variable or a wildcard"),
        ("RUN apk add --no-cache git", "no version"),
        ("RUN apk add git=~2.40", "a fuzzy (~) version"),
        ("RUN pip install requests", "no exact version"),
        ("RUN pip3 install requests>=2", "no exact version"),
        ("RUN python -m pip install numpy", "no exact version"),
        ("RUN uv pip install numpy", "no exact version"),
        ("RUN pip install -r requirements.txt", "cannot be checked here"),
        ("RUN pip install", "installs nothing this reader can see"),
        ("RUN npm install left-pad", "not judged here"),
        ("RUN cargo install ripgrep", "not judged here"),
    ],
)
def test_an_unpinned_install_is_reported_with_its_reason(run: str, reason: str) -> None:
    install = only(run)
    assert install.unpinned and reason in " ".join(install.unpinned), install


def test_pinned_pip_installs_and_options_with_values_are_understood() -> None:
    install = only("RUN pip install --no-cache-dir -i https://example.invalid/simple numpy==2.2.1 "
                   "pandas===2.3.0 'scipy[extra]==1.15.0'")  # fmt: skip
    assert not install.unpinned
    assert [(p.name, p.version) for p in install.packages] == [
        ("numpy", "2.2.1"),
        ("pandas", "2.3.0"),
        ("scipy", "1.15.0"),
    ]
    mixed = only("RUN apt-get -o Dpkg::Options::=--force-confold install -y tmux=3.3a-3")
    assert not mixed.unpinned and [p.name for p in mixed.packages] == ["tmux"]


def test_commands_that_install_nothing_are_not_installs() -> None:
    text = HEAD + (
        "RUN apt-get update && apt-get clean && useradd --create-home agent\n"
        "RUN echo pip install requests\n"  # text for echo, not a command
        "COPY . /app\n"
    )
    assert installs_in(text) == []


def test_installs_are_found_in_every_command_of_a_run_line() -> None:
    found = installs_in(
        HEAD + "RUN apt-get install -y tmux=3.3a-3 && pip install numpy==2.2.1 ; pip install x\n"
    )
    assert [i.manager for i in found] == ["apt", "pip", "pip"]
    assert [bool(i.unpinned) for i in found] == [False, False, True]
    assert all(i.line == 2 for i in found)

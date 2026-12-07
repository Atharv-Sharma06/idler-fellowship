"""Tests for cascadebench.config: layering, validation, path resolution and the fingerprint."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import subprocess
import sys
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from cascadebench import config
from cascadebench.config import (
    CONFIG_DIRNAME,
    DEFAULT_CONFIG_NAME,
    ENV_PREFIX,
    LOCAL_CONFIG_NAME,
    ROOT_ENV_VAR,
    BudgetSettings,
    ConcurrencySettings,
    ConfigError,
    LimitsSettings,
    LoggingSettings,
    PathsSettings,
    Settings,
    find_repo_root,
    fingerprint_payload,
    load_settings,
    overrides_from_strings,
    settings_fingerprint,
)
from cascadebench.hashing import canonical_json

REPO_ROOT = Path(__file__).resolve().parents[2]
SECTIONS = {
    "concurrency": ConcurrencySettings,
    "limits": LimitsSettings,
    "paths": PathsSettings,
    "budget": BudgetSettings,
    "logging": LoggingSettings,
}

# The fingerprint of the built-in defaults.  It changes whenever a default value, a setting's
# name or the fingerprint scheme changes, all of which alter what "the default configuration"
# means for an experiment, so the change must be deliberate.
DEFAULT_FINGERPRINT = "b655827cba7065d5c55752e722aa2a21f3ba5019e264dabf10fac0a4121a20f3"


def make_root(tmp_path: Path, default: str | None = None, local: str | None = None) -> Path:
    """Create a repository root with the given configuration files."""
    root = tmp_path / "repo"
    (root / CONFIG_DIRNAME).mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    if default is not None:
        (root / CONFIG_DIRNAME / DEFAULT_CONFIG_NAME).write_text(default, encoding="utf-8")
    if local is not None:
        (root / CONFIG_DIRNAME / LOCAL_CONFIG_NAME).write_text(local, encoding="utf-8")
    return root


def load(root: Path, overrides: dict[str, Any] | None = None, **env: str) -> Settings:
    return load_settings(overrides, root=root, env=env)


# --------------------------------------------------------------------------- defaults


def test_built_in_defaults(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    settings = load(root)
    assert settings.concurrency == ConcurrencySettings(trials=4, dev_agents=4, test_workers=4)
    assert settings.limits == LimitsSettings(
        cpus=2.0,
        memory_mb=4096,
        storage_mb=10240,
        agent_timeout_sec=1800.0,
        agent_setup_timeout_sec=360.0,
        verifier_timeout_sec=600.0,
        build_timeout_sec=600.0,
    )
    assert settings.budget.total_usd == 200.0
    assert settings.budget.safety_margin == 0.10
    assert settings.budget.spendable_usd == 180.0
    assert settings.logging == LoggingSettings(
        level="INFO", events_filename="events.jsonl", fsync=False
    )
    assert settings.root == root
    assert settings.paths == PathsSettings(
        jobs=root / "jobs",
        results=root / "results",
        generated_tasks=root / "generated",
        cache=root / ".cache",
    )
    assert isinstance(settings.concurrency.trials, int)
    assert isinstance(settings.limits.cpus, float)
    assert set(Settings.model_fields) == {*SECTIONS, "root"}


@pytest.mark.parametrize(
    ("total", "margin", "exact_total", "exact_margin", "spendable"),
    [
        (200.0, 0.10, "200.0", "0.1", "180.00"),
        (200, 0.15, "200.0", "0.15", "170.000"),
        (0.3, 0.1, "0.3", "0.1", "0.27"),
        (1234.56, 0.0, "1234.56", "0.0", "1234.560"),
        (0, 0.5, "0.0", "0.5", "0.00"),
    ],
)
def test_budget_is_available_as_exact_decimals(
    tmp_path: Path, total: float, margin: float, exact_total: str, exact_margin: str, spendable: str
) -> None:
    overrides = {"budget": {"total_usd": total, "safety_margin": margin}}
    budget = load(make_root(tmp_path), overrides).budget
    # The decimal number that was written, not the binary float nearest to it
    # (Decimal(0.1) would be 0.1000000000000000055511151231257827...).
    assert budget.total_usd_decimal == Decimal(exact_total)
    assert budget.safety_margin_decimal == Decimal(exact_margin)
    assert str(budget.total_usd_decimal) == exact_total
    assert str(budget.safety_margin_decimal) == exact_margin
    assert budget.spendable_usd_decimal == Decimal(spendable)
    assert budget.spendable_usd == float(Decimal(spendable))
    assert isinstance(budget.spendable_usd, float)


def test_default_toml_mirrors_the_built_in_defaults(tmp_path: Path) -> None:
    committed = REPO_ROOT / CONFIG_DIRNAME / DEFAULT_CONFIG_NAME
    with committed.open("rb") as handle:
        data = tomllib.load(handle)
    # Every setting is written out in the file, and nothing else is.
    assert set(data) == set(SECTIONS)
    for name, model in SECTIONS.items():
        assert set(data[name]) == set(model.model_fields), name

    bare = load(make_root(tmp_path / "bare"))
    with_file = load(
        make_root(tmp_path / "with-file", default=committed.read_text(encoding="utf-8"))
    )
    assert fingerprint_payload(with_file) == fingerprint_payload(bare)
    assert settings_fingerprint(with_file) == settings_fingerprint(bare) == DEFAULT_FINGERPRINT
    for name in PathsSettings.model_fields:
        assert getattr(with_file.paths, name).relative_to(with_file.root) == getattr(
            bare.paths, name
        ).relative_to(bare.root)


def test_the_real_repository_configuration_loads() -> None:
    settings = load_settings(root=REPO_ROOT, env={})
    assert settings.root == REPO_ROOT
    assert all(path.is_absolute() for path in settings.paths.model_dump().values())
    if not (REPO_ROOT / CONFIG_DIRNAME / LOCAL_CONFIG_NAME).exists():
        assert settings_fingerprint(settings) == DEFAULT_FINGERPRINT


# --------------------------------------------------------------------------- precedence


def test_layers_override_each_other_in_the_documented_order(tmp_path: Path) -> None:
    default = (
        "[concurrency]\ntrials = 11\ndev_agents = 11\ntest_workers = 11\n[budget]\ntotal_usd = 11\n"
    )
    local = "[concurrency]\ntrials = 22\ndev_agents = 22\ntest_workers = 22\n"
    env = {
        "CASCADEBENCH__CONCURRENCY__TRIALS": "33",
        "CASCADEBENCH__CONCURRENCY__DEV_AGENTS": "33",
    }
    overrides = {"concurrency": {"trials": 44}}

    everything = load(make_root(tmp_path / "a", default, local), overrides, **env)
    assert everything.concurrency == ConcurrencySettings(trials=44, dev_agents=33, test_workers=22)
    assert everything.budget.total_usd == 11.0, "untouched keys fall through to lower layers"
    assert everything.budget.safety_margin == 0.10, "... all the way down to the built-in default"
    assert everything.limits == LimitsSettings()

    without_overrides = load(make_root(tmp_path / "b", default, local), **env)
    assert without_overrides.concurrency == ConcurrencySettings(
        trials=33, dev_agents=33, test_workers=22
    )
    without_env = load(make_root(tmp_path / "c", default, local))
    assert without_env.concurrency == ConcurrencySettings(trials=22, dev_agents=22, test_workers=22)
    without_local = load(make_root(tmp_path / "d", default))
    assert without_local.concurrency == ConcurrencySettings(
        trials=11, dev_agents=11, test_workers=11
    )
    built_in = load(make_root(tmp_path / "e"))
    assert built_in.concurrency == ConcurrencySettings(trials=4, dev_agents=4, test_workers=4)
    # Overrides beat everything, including a local file and the environment on their own.
    assert load(make_root(tmp_path / "f", None, local), overrides).concurrency.trials == 44
    assert load(make_root(tmp_path / "g"), overrides, **env).concurrency.trials == 44
    assert load(make_root(tmp_path / "h", None, local), **env).concurrency.trials == 33


def test_a_layer_only_overrides_the_keys_it_sets(tmp_path: Path) -> None:
    root = make_root(
        tmp_path, "[limits]\ncpus = 8\nmemory_mb = 1024\n", "[limits]\nmemory_mb = 2048\n"
    )
    settings = load(root, {"limits.storage_mb": 5}, CASCADEBENCH__LIMITS__BUILD_TIMEOUT_SEC="7.5")
    assert settings.limits == LimitsSettings(
        cpus=8.0, memory_mb=2048, storage_mb=5, build_timeout_sec=7.5
    )


def test_overrides_may_be_nested_or_dotted(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    nested = load(root, {"concurrency": {"trials": 2}, "logging": {"level": "DEBUG"}})
    dotted = load(root, {"concurrency.trials": 2, "logging.level": "DEBUG"})
    mixed = load(root, {"concurrency": {"trials": 2}, "logging.level": "DEBUG"})
    assert nested == dotted == mixed
    assert (nested.concurrency.trials, nested.logging.level) == (2, "DEBUG")
    assert load(root, {}) == load(root) == load(root, None)
    assert load(root, {"budget": {}}) == load(root)


# --------------------------------------------------------------------------- unknown keys


@pytest.mark.parametrize(
    ("text", "fragments"),
    [
        (
            "[concurrency]\ntrails = 8\n",
            ["concurrency.trails: unknown key", "did you mean 'trials'?"],
        ),
        (
            "[concurency]\ntrials = 8\n",
            ["unknown section 'concurency'", "did you mean 'concurrency'?"],
        ),
        (
            "[limits]\nmemory = 1\ncpu = 2\n",
            ["limits.memory: unknown key", "limits.cpu: unknown key"],
        ),
        ("top_level = 1\n", ["unknown section 'top_level'"]),
        ("[paths]\njobs = 'x'\n[paths.nested]\na = 1\n", ["paths.nested: unknown key"]),
        ("concurrency = 5\n", ["concurrency: expected a table of settings, got int"]),
        ("[budget]\ntotal_usd = 5\nzzz = 1\n", ["budget.zzz: unknown key"]),
    ],
)
@pytest.mark.parametrize("which", [DEFAULT_CONFIG_NAME, LOCAL_CONFIG_NAME])
def test_unknown_keys_in_a_config_file_are_errors(
    tmp_path: Path, text: str, fragments: list[str], which: str
) -> None:
    root = make_root(tmp_path, **{"default" if which == DEFAULT_CONFIG_NAME else "local": text})
    with pytest.raises(ConfigError) as caught:
        load(root)
    message = str(caught.value)
    assert str(root / CONFIG_DIRNAME / which) in message, "the message names the file at fault"
    assert caught.value.source == str(root / CONFIG_DIRNAME / which)
    for fragment in fragments:
        assert fragment in message
    assert len(caught.value.problems) >= 1
    assert isinstance(caught.value, ValueError)


def test_unknown_keys_in_the_environment_and_in_overrides_are_errors(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    with pytest.raises(ConfigError) as caught:
        load(root, CASCADEBENCH__CONCURRENCY__TRAILS="8")
    assert "CASCADEBENCH__CONCURRENCY__TRAILS: unknown key (did you mean 'trials'?)" in str(
        caught.value
    )
    assert caught.value.source == "environment variables"
    with pytest.raises(ConfigError, match="unknown section 'concurency'"):
        load(root, CASCADEBENCH__CONCURENCY__TRIALS="8")
    with pytest.raises(ConfigError, match=r"concurrency\.trails: unknown key") as caught:
        load(root, {"concurrency": {"trails": 8}})
    assert caught.value.source == "overrides"
    with pytest.raises(ConfigError, match="unknown section 'nope'"):
        load(root, {"nope.key": 1})


# --------------------------------------------------------------------------- types and ranges


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ('[concurrency]\ntrials = "4"\n', "concurrency.trials: Input should be a valid integer"),
        ("[concurrency]\ntrials = 4.0\n", "concurrency.trials: Input should be a valid integer"),
        ("[concurrency]\ntrials = true\n", "concurrency.trials: Input should be a valid integer"),
        (
            "[concurrency]\ntrials = 0\n",
            "concurrency.trials: Input should be greater than or equal to 1",
        ),
        ("[concurrency]\ndev_agents = -3\n", "concurrency.dev_agents"),
        ("[concurrency]\ntest_workers = [4]\n", "concurrency.test_workers"),
        ("[limits]\ncpus = 0\n", "limits.cpus: Input should be greater than 0"),
        ("[limits]\ncpus = nan\n", "limits.cpus: Input should be a finite number"),
        ("[limits]\ncpus = inf\n", "limits.cpus: Input should be a finite number"),
        ('[limits]\ncpus = "2"\n', "limits.cpus: Input should be a valid number"),
        ("[limits]\nmemory_mb = 0\n", "limits.memory_mb"),
        ("[limits]\nmemory_mb = 1.5\n", "limits.memory_mb: Input should be a valid integer"),
        ("[limits]\nagent_timeout_sec = 0\n", "limits.agent_timeout_sec"),
        ("[limits]\nverifier_timeout_sec = -1.0\n", "limits.verifier_timeout_sec"),
        ("[budget]\ntotal_usd = -1\n", "budget.total_usd"),
        ("[budget]\nsafety_margin = 1.0\n", "budget.safety_margin: Input should be less than 1"),
        ("[budget]\nsafety_margin = -0.1\n", "budget.safety_margin"),
        ('[logging]\nlevel = "debug"\n', "logging.level"),
        ("[logging]\nfsync = 1\n", "logging.fsync: Input should be a valid boolean"),
        ('[logging]\nfsync = "false"\n', "logging.fsync: Input should be a valid boolean"),
        ('[logging]\nevents_filename = ""\n', "logging.events_filename"),
        ('[logging]\nevents_filename = "sub/dir.jsonl"\n', "logging.events_filename"),
        ("[paths]\njobs = 5\n", "paths.jobs"),
        ('[paths]\njobs = ""\n', "paths.jobs"),
        ("[paths]\ncache = 2026-12-05\n", "paths.cache"),
    ],
)
def test_wrongly_typed_or_out_of_range_values_are_errors(
    tmp_path: Path, text: str, fragment: str
) -> None:
    root = make_root(tmp_path, local=text)
    with pytest.raises(ConfigError) as caught:
        load(root)
    assert fragment in str(caught.value)
    assert "local.toml" in caught.value.source


def test_whole_numbers_are_accepted_for_float_settings(tmp_path: Path) -> None:
    settings = load(make_root(tmp_path, "[limits]\ncpus = 3\n[budget]\ntotal_usd = 50\n"))
    assert (settings.limits.cpus, settings.budget.total_usd) == (3.0, 50.0)
    assert isinstance(settings.limits.cpus, float)
    assert load(make_root(tmp_path / "zero"), {"budget.total_usd": 0}).budget.spendable_usd == 0.0


def test_malformed_toml_is_reported_with_its_file(tmp_path: Path) -> None:
    root = make_root(tmp_path, default="[concurrency\ntrials = 4\n")
    with pytest.raises(ConfigError, match="not valid TOML") as caught:
        load(root)
    assert caught.value.source == str(root / CONFIG_DIRNAME / DEFAULT_CONFIG_NAME)


def test_errors_list_every_problem_of_the_layer(tmp_path: Path) -> None:
    root = make_root(
        tmp_path, local='[concurrency]\ntrials = "x"\ndev_agents = 0\n[logging]\nlevel = "LOUD"\n'
    )
    with pytest.raises(ConfigError) as caught:
        load(root)
    assert len(caught.value.problems) == 3
    assert "(got 'x')" in str(caught.value)
    revived = pickle.loads(pickle.dumps(caught.value))
    assert (revived.source, revived.problems, str(revived)) == (
        caught.value.source,
        caught.value.problems,
        str(caught.value),
    )


# --------------------------------------------------------------------------- environment


def test_environment_values_are_parsed_by_the_type_of_the_setting(tmp_path: Path) -> None:
    settings = load(
        make_root(tmp_path),
        CASCADEBENCH__CONCURRENCY__TRIALS="16",
        CASCADEBENCH__LIMITS__CPUS="0.5",
        CASCADEBENCH__LIMITS__MEMORY_MB="512",
        CASCADEBENCH__BUDGET__TOTAL_USD="12",
        CASCADEBENCH__BUDGET__SAFETY_MARGIN="0",
        CASCADEBENCH__LOGGING__LEVEL="WARNING",
        CASCADEBENCH__LOGGING__FSYNC="true",
        CASCADEBENCH__LOGGING__EVENTS_FILENAME="123",
        CASCADEBENCH__PATHS__JOBS="/data/jobs",
        CASCADEBENCH__PATHS__CACHE="2026-12-05",
    )
    assert settings.concurrency.trials == 16
    assert settings.limits.cpus == 0.5
    assert settings.limits.memory_mb == 512
    assert settings.budget.total_usd == 12.0
    assert settings.budget.safety_margin == 0.0
    assert settings.logging.level == "WARNING"
    assert settings.logging.fsync is True
    assert settings.logging.events_filename == "123", "text settings take the text verbatim"
    assert settings.paths.jobs == Path("/data/jobs")
    assert settings.paths.cache == settings.root / "2026-12-05"
    for text, expected in [("false", False), ("0", False), ("1", True), ("True", True)]:
        assert (
            load(make_root(tmp_path / text), CASCADEBENCH__LOGGING__FSYNC=text).logging.fsync
            is expected
        )


@pytest.mark.parametrize(
    ("name", "value", "fragment"),
    [
        (
            "CASCADEBENCH__CONCURRENCY__TRIALS",
            "four",
            "CASCADEBENCH__CONCURRENCY__TRIALS: Input should be a valid integer",
        ),
        ("CASCADEBENCH__CONCURRENCY__TRIALS", "4.5", "CASCADEBENCH__CONCURRENCY__TRIALS"),
        ("CASCADEBENCH__CONCURRENCY__TRIALS", "", "CASCADEBENCH__CONCURRENCY__TRIALS"),
        ("CASCADEBENCH__CONCURRENCY__TRIALS", "0", "greater than or equal to 1"),
        (
            "CASCADEBENCH__LIMITS__CPUS",
            "nan",
            "CASCADEBENCH__LIMITS__CPUS: Input should be a finite number",
        ),
        ("CASCADEBENCH__LOGGING__FSYNC", "maybe", "CASCADEBENCH__LOGGING__FSYNC"),
        ("CASCADEBENCH__LOGGING__LEVEL", "info", "CASCADEBENCH__LOGGING__LEVEL"),
        ("CASCADEBENCH__CONCURRENCY", "4", "expected the form CASCADEBENCH__SECTION__KEY"),
        (
            "CASCADEBENCH__CONCURRENCY__TRIALS__EXTRA",
            "4",
            "expected the form CASCADEBENCH__SECTION__KEY",
        ),
        ("CASCADEBENCH____TRIALS", "4", "expected the form CASCADEBENCH__SECTION__KEY"),
        ("CASCADEBENCH__", "4", "expected the form CASCADEBENCH__SECTION__KEY"),
    ],
)
def test_bad_environment_variables_are_errors(
    tmp_path: Path, name: str, value: str, fragment: str
) -> None:
    with pytest.raises(ConfigError) as caught:
        load_settings(root=make_root(tmp_path), env={name: value})
    assert fragment in str(caught.value)
    assert caught.value.source == "environment variables"


def test_environment_names_are_case_insensitive_and_unrelated_ones_ignored(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    env = {
        "CASCADEBENCH__Concurrency__Trials": "9",
        "CASCADEBENCH_ROOT": str(tmp_path / "ignored-because-root-is-explicit"),
        "CASCADEBENCH_CONCURRENCY_TRIALS": "1",
        "CASCADEBENCHX__CONCURRENCY__TRIALS": "1",
        "cascadebench__concurrency__trials": "1",
        "OTHER__CONCURRENCY__TRIALS": "1",
        "PATH": "/usr/bin",
    }
    assert load_settings(root=root, env=env).concurrency.trials == 9
    with pytest.raises(ConfigError, match="sets the same key as"):
        load_settings(
            root=root,
            env={
                "CASCADEBENCH__CONCURRENCY__TRIALS": "1",
                "CASCADEBENCH__concurrency__trials": "2",
            },
        )
    assert ENV_PREFIX == "CASCADEBENCH__"


def test_the_process_environment_is_used_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_root(tmp_path)
    for name in [name for name in os.environ if name.startswith(ENV_PREFIX)]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CASCADEBENCH__CONCURRENCY__TEST_WORKERS", "7")
    monkeypatch.setenv(ROOT_ENV_VAR, str(root))
    settings = load_settings()
    assert settings.root == root
    assert settings.concurrency.test_workers == 7
    assert find_repo_root() == root


# --------------------------------------------------------------------------- overrides


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"concurrency.trials": "8"}, "concurrency.trials: Input should be a valid integer"),
        ({"concurrency": {"trials": 8.0}}, "concurrency.trials: Input should be a valid integer"),
        ({"concurrency": 8}, "'concurrency': expected a table of settings or the dotted form"),
        ({"concurrency.trials.extra": 8}, "expected the form 'section.key'"),
        ({".trials": 8}, "expected the form 'section.key'"),
        ({"concurrency.": 8}, "expected the form 'section.key'"),
        ({5: 8}, "override keys must be strings"),
        (
            {"concurrency": {"trials": 1}, "concurrency.trials": 2},
            "concurrency.trials: given more than once",
        ),
        ({"logging.fsync": "true"}, "logging.fsync: Input should be a valid boolean"),
    ],
)
def test_bad_overrides_are_errors(tmp_path: Path, overrides: dict[Any, Any], fragment: str) -> None:
    with pytest.raises(ConfigError) as caught:
        load(make_root(tmp_path), overrides)
    assert fragment in str(caught.value)
    assert caught.value.source == "overrides"


def test_overrides_must_be_a_mapping(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="overrides must be a mapping"):
        load_settings(["concurrency.trials=8"], root=make_root(tmp_path), env={})  # type: ignore[arg-type]


def test_overrides_from_strings(tmp_path: Path) -> None:
    parsed = overrides_from_strings(
        [
            "concurrency.trials=8",
            "limits.cpus=1.5",
            "logging.fsync=yes",
            "logging.level=ERROR",
            "paths.results=/mnt/results=odd",
            " budget.total_usd =75",
        ]
    )
    assert parsed == {
        "concurrency": {"trials": 8},
        "limits": {"cpus": 1.5},
        "logging": {"fsync": True, "level": "ERROR"},
        "paths": {"results": Path("/mnt/results=odd")},
        "budget": {"total_usd": 75.0},
    }
    assert type(parsed["concurrency"]["trials"]) is int
    settings = load(make_root(tmp_path), parsed)
    assert settings.concurrency.trials == 8
    assert settings.paths.results == Path("/mnt/results=odd")
    assert overrides_from_strings([]) == {}
    for bad, fragment in [
        (["concurrency.trials"], "expected the form 'section.key=value'"),
        (["trials=8"], "expected the form 'section.key=value'"),
        (["a.b.c=8"], "expected the form 'section.key=value'"),
        (["=8"], "expected the form 'section.key=value'"),
        (["concurrency.trials=eight"], "concurrency.trials: Input should be a valid integer"),
        (["concurrency.trails=8"], "concurrency.trails: unknown key (did you mean 'trials'?)"),
        (["concurrency.trials=1", "concurrency.trials=2"], "sets the same key as"),
    ]:
        with pytest.raises(ConfigError) as caught:
            overrides_from_strings(bad)
        assert fragment in str(caught.value)
        assert caught.value.source == "override strings"
    with pytest.raises(TypeError):
        overrides_from_strings("concurrency.trials=8")


# --------------------------------------------------------------------------- paths


def test_paths_are_resolved_against_the_root_unless_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = make_root(
        tmp_path,
        '[paths]\njobs = "out/jobs"\nresults = "/srv/results"\ngenerated_tasks = "~/tasks"\n'
        'cache = "a/../b/./c"\n',
    )
    settings = load(root)
    assert settings.paths.jobs == root / "out" / "jobs"
    assert settings.paths.results == Path("/srv/results")
    assert settings.paths.generated_tasks == tmp_path / "home" / "tasks"
    assert settings.paths.cache == root / "b" / "c"
    assert all(path.is_absolute() for path in settings.paths.model_dump().values())
    assert not (root / "out").exists(), "resolving a path never creates it"
    # Resolution does not depend on the working directory.
    monkeypatch.chdir(tmp_path)
    assert load(root).paths == settings.paths
    assert load(root, {"paths.jobs": Path("elsewhere")}).paths.jobs == root / "elsewhere"
    assert load(root, {"paths.jobs": ".."}).paths.jobs == root.parent


def test_a_home_directory_that_cannot_be_expanded_is_a_config_error(tmp_path: Path) -> None:
    root = make_root(tmp_path, local='[paths]\njobs = "~no-such-user-for-this-test/jobs"\n')
    with pytest.raises(ConfigError, match="cannot expand the home directory") as caught:
        load(root)
    assert caught.value.source == "the merged settings"
    with pytest.raises(ConfigError, match="must not be an empty path"):
        find_repo_root("", env={})


def test_settings_built_directly_also_have_absolute_paths(tmp_path: Path) -> None:
    settings = Settings(root=tmp_path)
    assert settings.paths.jobs == tmp_path / "jobs"
    assert settings.paths.cache == tmp_path / ".cache"
    custom = Settings(root=str(tmp_path), paths=PathsSettings(jobs=Path("x"), results=Path("/abs")))
    assert (custom.paths.jobs, custom.paths.results) == (tmp_path / "x", Path("/abs"))
    assert Settings.model_validate(settings.model_dump()) == settings
    with pytest.raises(ValidationError, match="root must be an absolute path"):
        Settings(root=Path("relative"))
    with pytest.raises(ValidationError, match="root"):
        Settings()  # type: ignore[call-arg]


def test_settings_are_immutable_and_strict(tmp_path: Path) -> None:
    settings = load(make_root(tmp_path))
    with pytest.raises(ValidationError):
        settings.concurrency.trials = 9  # type: ignore[misc]
    with pytest.raises(ValidationError):
        settings.concurrency = ConcurrencySettings(trials=9)  # type: ignore[misc]
    with pytest.raises(ValidationError):
        ConcurrencySettings(trials="4")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ConcurrencySettings(trials=4, unknown=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(root=tmp_path, extra_section={})  # type: ignore[call-arg]
    assert config._SECTIONS == SECTIONS
    assert set(config._Schema.model_fields) == set(SECTIONS)


# --------------------------------------------------------------------------- repository root


def test_find_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_root(tmp_path)
    assert find_repo_root(root, env={}) == root
    assert find_repo_root(str(root), env={ROOT_ENV_VAR: "/ignored"}) == root
    assert find_repo_root(env={ROOT_ENV_VAR: str(root)}) == root
    # Without a hint, the root is found above the installed package.
    assert find_repo_root(env={}) == REPO_ROOT
    assert find_repo_root(env={ROOT_ENV_VAR: ""}) == REPO_ROOT
    monkeypatch.chdir(root)
    assert find_repo_root(".", env={}) == root
    with pytest.raises(ConfigError, match="is not a directory") as caught:
        find_repo_root(tmp_path / "missing", env={})
    assert caught.value.source == "the root argument"
    with pytest.raises(ConfigError, match="is not a directory") as caught:
        find_repo_root(env={ROOT_ENV_VAR: str(tmp_path / "missing")})
    assert caught.value.source == ROOT_ENV_VAR
    with pytest.raises(ConfigError):
        load_settings(root=root / "pyproject.toml", env={})


def test_root_discovery_falls_back_to_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_root(tmp_path)
    nested = root / "deep" / "inside"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    # Pretend the package is installed outside any checkout, and only recognise roots below
    # tmp_path, so that the result does not depend on where the test's temporary files live.
    monkeypatch.setattr(
        config, "__file__", str(tmp_path / "site-packages" / "cascadebench" / "config.py")
    )
    real_check = config._is_repo_root
    monkeypatch.setattr(
        config,
        "_is_repo_root",
        lambda candidate: tmp_path in candidate.parents and real_check(candidate),
    )
    assert find_repo_root(env={}) == root
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError, match="no repository root found"):
        find_repo_root(env={})


def test_optional_files(tmp_path: Path) -> None:
    only_local = load(make_root(tmp_path / "a", None, "[concurrency]\ntrials = 6\n"))
    assert only_local.concurrency.trials == 6
    empty_files = load(make_root(tmp_path / "b", "", "# nothing here\n"))
    assert fingerprint_payload(empty_files) == fingerprint_payload(load(make_root(tmp_path / "c")))
    (tmp_path / "c" / "repo" / CONFIG_DIRNAME / "unrelated.toml").write_text(
        "x = [", encoding="utf-8"
    )
    assert load(tmp_path / "c" / "repo").concurrency.trials == 4


# --------------------------------------------------------------------------- fingerprint


def test_fingerprint_is_the_sha256_of_the_canonical_settings_without_paths(tmp_path: Path) -> None:
    settings = load(make_root(tmp_path))
    payload = fingerprint_payload(settings)
    assert payload == {
        "budget": {"safety_margin": 0.1, "total_usd": 200.0},
        "concurrency": {"dev_agents": 4, "test_workers": 4, "trials": 4},
        "limits": {
            "agent_setup_timeout_sec": 360.0,
            "agent_timeout_sec": 1800.0,
            "build_timeout_sec": 600.0,
            "cpus": 2.0,
            "memory_mb": 4096,
            "storage_mb": 10240,
            "verifier_timeout_sec": 600.0,
        },
        "logging": {"events_filename": "events.jsonl", "fsync": False, "level": "INFO"},
    }
    fingerprint = settings_fingerprint(settings)
    assert fingerprint == hashlib.sha256(canonical_json(payload)).hexdigest()
    assert fingerprint == DEFAULT_FINGERPRINT
    assert json.loads(canonical_json(payload)) == payload
    assert str(tmp_path) not in canonical_json(payload).decode()
    with pytest.raises(TypeError):
        settings_fingerprint(settings.concurrency)  # type: ignore[arg-type]


def test_fingerprint_ignores_machine_local_paths(tmp_path: Path) -> None:
    here = load(make_root(tmp_path / "here"))
    there = load(
        make_root(tmp_path / "there", local='[paths]\njobs = "/scratch/jobs"\ncache = "c"\n'),
        {"paths.results": "/elsewhere"},
        CASCADEBENCH__PATHS__GENERATED_TASKS="gen",
    )
    assert here.root != there.root
    assert here.paths != there.paths
    assert settings_fingerprint(here) == settings_fingerprint(there) == DEFAULT_FINGERPRINT


def changed_value(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if isinstance(value, float):
        return value / 2 + 0.01
    if value == "INFO":
        return "DEBUG"
    return value + ".changed"


EXPERIMENT_KEYS = [
    (section, key)
    for section, model in SECTIONS.items()
    if section != "paths"
    for key in model.model_fields
]


@pytest.mark.parametrize(("section", "key"), EXPERIMENT_KEYS)
def test_fingerprint_changes_with_every_other_setting(
    tmp_path: Path, section: str, key: str
) -> None:
    root = make_root(tmp_path)
    baseline = load(root)
    value = changed_value(getattr(getattr(baseline, section), key))
    changed = load(root, {section: {key: value}})
    assert getattr(getattr(changed, section), key) == value
    assert settings_fingerprint(changed) != settings_fingerprint(baseline)
    assert settings_fingerprint(load(root, {section: {key: value}})) == settings_fingerprint(
        changed
    )


def test_fingerprint_does_not_depend_on_how_a_value_was_written(tmp_path: Path) -> None:
    as_integers = load(make_root(tmp_path / "a", "[limits]\ncpus = 2\n[budget]\ntotal_usd = 200\n"))
    as_floats = load(make_root(tmp_path / "b", "[limits]\ncpus = 2.0\n[budget]\ntotal_usd = 2e2\n"))
    from_env = load(
        make_root(tmp_path / "c"),
        CASCADEBENCH__LIMITS__CPUS="2",
        CASCADEBENCH__BUDGET__TOTAL_USD="200.00",
    )
    from_overrides = load(make_root(tmp_path / "d"), {"limits.cpus": 2, "budget.total_usd": 200})
    fingerprints = {
        settings_fingerprint(item) for item in (as_integers, as_floats, from_env, from_overrides)
    }
    assert fingerprints == {DEFAULT_FINGERPRINT}


def test_fingerprint_is_stable_across_processes_and_hash_seeds(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    script = (
        "import sys; from cascadebench.config import load_settings, settings_fingerprint; "
        "print(settings_fingerprint(load_settings({'concurrency.trials': 3}, root=sys.argv[1], env={})))"
    )
    expected = settings_fingerprint(load(root, {"concurrency.trials": 3}))
    for hash_seed in ("0", "123"):
        completed = subprocess.run(
            [sys.executable, "-c", script, str(root)],
            env={**os.environ, "PYTHONHASHSEED": hash_seed},
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        assert completed.stdout.strip() == expected

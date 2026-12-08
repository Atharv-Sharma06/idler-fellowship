"""The sampling and the agent options of a gateway condition, as the experiment spec states them.

Independent review findings R2-F4 (a paid condition must send no temperature a model rejects) and
R2-F3 (a paid condition must not send values into the task container).  The rule itself is tested
for every model class in ``tests/harbor/test_harbor_paid_sampling.py``; here the spec says it:
the word ``"provider-default"`` in the TOML, its effect on the agent options, the spec hash and the
manifest, and the refusals at load time.  No gateway is started and no provider is contacted.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from route_fakes import GATEWAY_URL, LOCAL_URL, gateway_files

from cascadebench.config import Settings
from cascadebench.harbor.routes import DEFAULT_LOCAL_ALIAS, GATEWAY_AGENT_OPTIONS, PROVIDER_DEFAULT
from cascadebench.runner import ExperimentSpec, SpecError, load_spec, spec_hash
from cascadebench.runner.layout import build_manifest

OPUS = "claude-opus-5-5"  # removed sampling: any number is rejected
SONNET = "claude-sonnet-5-5"  # only the default (1.0) is accepted
OLDER = "claude-sonnet-4-6"  # takes 0 to 1

GATEWAY_TOML = """
name = "rt-gateway"
tasks = ["tasks/a"]
attempts = 1
[routes]
gateway_config = "gateway.toml"
[[conditions]]
id = "gw"
agent = "terminus-2"
route = "gateway"
model = "anthropic/{model}"
base_url = "{url}"
api_key_name = "CB_GATEWAY_TOKEN"
kwargs = {{ {kwargs} }}
[conditions.sampling]
temperature = {temperature}
max_tokens = 4096
seed = "unseeded"
[conditions.cost]
expected_usd = "0.40"
upper_usd = "1.25"
assumption = "stated for the test"
"""

LOCAL_TOML = """
name = "rt-local"
tasks = ["tasks/a"]
attempts = 1
[[conditions]]
id = "local-qwen"
agent = "terminus-2"
route = "local"
model = "openai/{alias}"
base_url = "{url}"
api_key_name = "CB_LOCAL_DUMMY"
api_key_value = "dummy"
kwargs = {{ max_turns = "30" }}
[conditions.sampling]
temperature = {temperature}
max_tokens = 8192
seed = "unseeded"
[conditions.model_info]
max_input_tokens = 57344
max_output_tokens = 8192
"""


def load_gateway(
    tmp_path: Path,
    temperature: str,
    *,
    model: str = OPUS,
    kwargs: str = 'max_turns = "20"',
    extra: str = "",
) -> ExperimentSpec:
    """Write a gateway spec (and the gateway files it must fit) and load it."""
    gateway_files(
        tmp_path,
        directory="configs",
        experiment="rt-gateway",
        models=(model,),
        plan_model=model,
        plan_condition="gw",
    )
    text = GATEWAY_TOML.format(
        model=model, url=GATEWAY_URL, kwargs=kwargs, temperature=temperature
    ).replace("[conditions.sampling]", extra + "[conditions.sampling]")
    path = tmp_path / "configs" / "exp.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_spec(path)


def load_local(tmp_path: Path, temperature: str) -> ExperimentSpec:
    path = tmp_path / "configs" / "local.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        LOCAL_TOML.format(alias=DEFAULT_LOCAL_ALIAS, url=LOCAL_URL, temperature=temperature)
    )
    return load_spec(path)


def word() -> str:
    return f'"{PROVIDER_DEFAULT}"'


# ----------------------------------------------------------------- the word: nothing is sent


@pytest.mark.parametrize("model", [OPUS, SONNET, OLDER])
def test_the_word_loads_for_every_class_of_model_and_sends_no_temperature(
    tmp_path: Path, model: str
) -> None:
    condition = load_gateway(tmp_path, word(), model=model).condition("gw")
    assert condition.sampling is not None and condition.sampling.temperature == PROVIDER_DEFAULT
    options = condition.agent_json_kwargs()
    assert "temperature" not in options  # Terminus-2 sends none for an absent option
    assert options["llm_call_kwargs"] == {"max_tokens": 4096}
    assert "temperature" not in condition.all_kwargs()
    assert "temperature" not in condition.route_request().kwargs


def test_the_word_is_part_of_the_spec_hash_and_the_manifest(
    tmp_path: Path, settings: Settings
) -> None:
    # The same files and paths both times: the temperature is the only difference between the specs
    # (the hash covers absolute paths), and 1.0 is what the provider does anyway.
    unsent = load_gateway(tmp_path, word(), model=SONNET)
    sent = load_gateway(tmp_path, "1.0", model=SONNET)
    assert spec_hash(unsent) != spec_hash(sent)
    assert unsent.condition("gw").model_dump(mode="json")["sampling"]["temperature"] == (
        PROVIDER_DEFAULT
    )
    manifest = build_manifest(
        spec=unsent, settings=settings, snapshots=[], overlay=None, overlay_sha256=None
    )
    [recorded] = manifest["conditions"]
    assert recorded["sampling"]["temperature"] == PROVIDER_DEFAULT
    assert manifest["spec_hash"] == spec_hash(unsent)
    other = build_manifest(
        spec=sent, settings=settings, snapshots=[], overlay=None, overlay_sha256=None
    )
    assert other["conditions"][0]["sampling"]["temperature"] == 1.0
    assert other["spec_hash"] != manifest["spec_hash"]


def test_the_hash_of_the_word_is_stable_for_the_same_spec(tmp_path: Path) -> None:
    first = load_gateway(tmp_path, word(), model=SONNET)
    second = load_gateway(tmp_path, word(), model=SONNET)  # the same files, loaded again
    assert spec_hash(first) == spec_hash(second)


def test_two_conditions_that_differ_only_in_sending_a_temperature_are_different_conditions(
    tmp_path: Path,
) -> None:
    sent = load_gateway(tmp_path, "1.0", model=SONNET).condition("gw")
    unsent = load_gateway(tmp_path, word(), model=SONNET).condition("gw")
    assert sent.identity() != unsent.identity()


# ------------------------------------------------------------ a number, by the model's class


def test_a_number_is_refused_for_a_model_that_removed_sampling(tmp_path: Path) -> None:
    for value in ("0.5", "1.0", "0", "2"):
        with pytest.raises(SpecError, match="removed temperature, top_p and top_k"):
            load_gateway(tmp_path, value, model=OPUS)


def test_sonnet_and_haiku_5_5_take_only_the_default(tmp_path: Path) -> None:
    condition = load_gateway(tmp_path, "1.0", model=SONNET).condition("gw")
    assert condition.agent_json_kwargs()["temperature"] == 1.0
    assert condition.route_request().kwargs["temperature"] == 1.0
    for value in ("0.5", "0", "1.5", "2"):
        with pytest.raises(SpecError, match="accepts only the default temperature"):
            load_gateway(tmp_path, value, model=SONNET)


def test_the_older_models_take_the_apis_range_and_no_more(tmp_path: Path) -> None:
    condition = load_gateway(tmp_path, "0.3", model=OLDER).condition("gw")
    assert condition.agent_json_kwargs()["temperature"] == 0.3
    for value in ("1.5", "2"):
        with pytest.raises(SpecError, match=r"takes a temperature from 0 to 1\.0"):
            load_gateway(tmp_path, value, model=OLDER)


@pytest.mark.parametrize(
    "value", ['"hot"', '""', "true", "false", "3", "-0.5", "[1.0]", "nan", "inf"]
)
def test_what_is_not_a_number_of_the_range_never_loads(tmp_path: Path, value: str) -> None:
    with pytest.raises(SpecError):
        load_gateway(tmp_path, value, model=SONNET)


@pytest.mark.parametrize(
    "value", ['"Provider-Default"', '"provider_default"', '" provider-default"']
)
def test_only_the_exact_word_means_nothing_is_sent(tmp_path: Path, value: str) -> None:
    with pytest.raises(SpecError):
        load_gateway(tmp_path, value, model=OPUS)


# ------------------------------------------------------------------------------ the local route


def test_the_local_route_keeps_an_explicit_number_and_refuses_the_word(tmp_path: Path) -> None:
    spec = load_local(tmp_path, "0.7")
    assert spec.condition("local-qwen").agent_json_kwargs()["temperature"] == 0.7
    with pytest.raises(SpecError, match="gateway route"):
        load_local(tmp_path, word())


# ----------------------------------------------------------------- the agent options (R2-F3)


@pytest.mark.parametrize(
    ("option", "reason"),
    [
        ("extra_env", "shell environment of the task container"),
        ("llm_backend", "only the LiteLLM client"),
        ("use_responses_api", "path that the gateway does not serve"),
        ("max_thinking_tokens", "budget_tokens"),
        ("interleaved_thinking", "has not been checked"),
        ("top_p", "not on the allow-list"),
        ("top_k", "not on the allow-list"),
        ("anything_else", "not on the allow-list"),
    ],
)
def test_a_gateway_condition_refuses_every_option_that_is_not_on_the_allow_list(
    tmp_path: Path, option: str, reason: str
) -> None:
    with pytest.raises(SpecError, match="not allowed on a gateway condition") as raised:
        load_gateway(tmp_path, word(), kwargs=f'max_turns = "20", {option} = "x"')
    assert option in str(raised.value) and reason in str(raised.value)


def test_the_message_lists_what_is_allowed(tmp_path: Path) -> None:
    with pytest.raises(SpecError) as raised:
        load_gateway(tmp_path, word(), kwargs='extra_env = "A=b"')
    for name in GATEWAY_AGENT_OPTIONS:
        assert name in str(raised.value)


@pytest.mark.parametrize(
    "kwargs",
    [
        'max_turns = "20"',
        'enable_summarize = "false", max_turns = "20"',
        'proactive_summarization_threshold = "8000", max_turns = "20"',
        'parser_name = "json", max_turns = "20"',
    ],
)
def test_the_options_of_the_allow_list_still_load(tmp_path: Path, kwargs: str) -> None:
    condition = load_gateway(tmp_path, word(), kwargs=kwargs).condition("gw")
    assert set(condition.agent_kwargs()) <= GATEWAY_AGENT_OPTIONS


def test_the_effort_of_a_condition_is_an_allowed_option(tmp_path: Path) -> None:
    condition = load_gateway(tmp_path, word(), extra='effort = "medium"\n').condition("gw")
    assert condition.agent_kwargs()["reasoning_effort"] == "medium"


def test_every_option_the_runner_writes_for_a_gateway_condition_is_on_the_allow_list(
    tmp_path: Path,
) -> None:
    condition = load_gateway(
        tmp_path,
        "1.0",
        model=SONNET,
        kwargs='max_turns = "20", enable_summarize = "false"',
        extra='effort = "medium"\n',
    ).condition("gw")
    written = set(condition.all_kwargs())
    assert {"temperature", "llm_call_kwargs", "session_id_headers", "reasoning_effort"} <= written
    assert written <= GATEWAY_AGENT_OPTIONS


def test_the_allow_list_is_exactly_this_and_adding_a_name_is_a_decision() -> None:
    expected = {
        "temperature",
        "llm_call_kwargs",
        "model_info",
        "record_terminal_session",
        "session_id_headers",
        "reasoning_effort",
        "max_turns",
        "enable_summarize",
        "proactive_summarization_threshold",
        "parser_name",
    }
    assert sorted(GATEWAY_AGENT_OPTIONS) == sorted(expected)


def test_the_local_route_is_not_held_to_the_paid_allow_list(tmp_path: Path) -> None:
    path = tmp_path / "configs" / "local.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = LOCAL_TOML.format(alias=DEFAULT_LOCAL_ALIAS, url=LOCAL_URL, temperature="1.0")
    path.write_text(
        text.replace('kwargs = { max_turns = "30" }', 'kwargs = { parser_name = "json" }')
    )
    assert load_spec(path).condition("local-qwen").agent_kwargs() == {"parser_name": "json"}

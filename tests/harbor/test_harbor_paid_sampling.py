"""The sampling temperature of a paid (gateway) condition, for every class of model and both routes.

Independent review finding R2-F4: the route rule required an explicit temperature between 0 and 2
and the template suggested 0.5, but the Claude 5.5 models reject a non-default ``temperature``,
``top_p`` and ``top_k`` with HTTP 400 (Opus 5.5 rejects any value), so every trial of the pilot
would have ended as a ``BadRequestError``: no money lost, no result either.  The rule now is

* a condition that sends **no** temperature (``sampling.temperature = "provider-default"`` in the
  spec; the option is then left out of the agent options) is accepted for every model;
* a number is accepted only for a model that :data:`PAID_SAMPLING` says takes one: the default (1.0)
  for Sonnet 5.5 and Haiku 5.5, any value of the API's own range (0 to 1) for the older models, and
  never for a model whose sampling parameters were removed (Opus 5.5, Opus 5, Fable, Mythos, ...); a
  model that is not in the table takes none (fail closed);
* the local route keeps the explicit number, 0 to 2 (reproducibility with Ollama).

Nothing here contacts a provider: the table is the documented behaviour, not a measurement.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cascadebench.budget import load_price_table
from cascadebench.harbor import RouteError, RouteRequest, check_route
from cascadebench.harbor.routes import (
    DEFAULT_ROUTE_POLICY,
    DEFAULT_TEMPERATURE,
    PAID_SAMPLING,
    PAID_TEMPERATURE_MAX,
    PROVIDER_DEFAULT,
    check_harbor_config,
)

REPO = Path(__file__).resolve().parents[2]
GATEWAY_URL = "http://127.0.0.1:18435"
LOCAL_URL = "http://127.0.0.1:11435/v1"

REMOVED = [
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
    "claude-sonnet-5",
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-fable-5",
    "claude-mythos-5-2",
    "claude-mythos-5-1",
    "claude-mythos-5",
]
DEFAULT_ONLY = ["claude-sonnet-5-5", "claude-haiku-5-5"]
IN_RANGE = ["claude-opus-4-6", "claude-opus-4-5", "claude-sonnet-4-6", "claude-haiku-4-5"]
#: Not in the table: a model of the future, and a dated snapshot of a known one.
UNKNOWN = ["claude-future-9", "claude-opus-5-5-20261101", "claude-haiku-4-5-20251001"]

NOT_SENT = ["absent", None]  # "absent" is the key left out; None is a key that is null
THE_DEFAULT = [1.0, 1, "1.0", "1"]
#: Inside the API's range (0 to 1) and not the default.
BELOW_DEFAULT = [0, 0.0, 0.25, 0.5, 0.9999, "0.5", "0"]
#: Numbers the spec's own range (0 to 2) allows and the Claude API does not (it takes 0.0 to 1.0).
ABOVE_THE_API_RANGE = [1.0001, 1.5, 2, 2.0, "1.5", "2"]
OTHER_NUMBERS = [*BELOW_DEFAULT, *ABOVE_THE_API_RANGE]
NOT_NUMBERS = [
    3,
    -0.1,
    2.0001,
    "hot",
    "",
    True,
    False,
    float("nan"),
    float("inf"),
    -float("inf"),
    PROVIDER_DEFAULT,  # a spec word: the spec leaves the option out, it never reaches the agent
    [1.0],
    {"value": 1.0},
]


def paid(model: str, temperature: object = "absent", **kwargs: object) -> RouteRequest:
    options: dict[str, object] = {
        "llm_call_kwargs": {"max_tokens": 4096},
        "record_terminal_session": False,
        "session_id_headers": ["X-Session-ID"],
        **kwargs,
    }
    if temperature != "absent":
        options["temperature"] = temperature
    return RouteRequest(
        agent="terminus-2",
        route="gateway",
        model=f"anthropic/{model}",
        base_url=GATEWAY_URL,
        api_key_name="CB_GATEWAY_TOKEN",
        kwargs=options,
    )


def local(temperature: object = "absent") -> RouteRequest:
    options: dict[str, object] = {
        "llm_call_kwargs": {"max_tokens": 8192},
        "record_terminal_session": False,
        "model_info": {
            "max_input_tokens": 57344,
            "max_output_tokens": 8192,
            "input_cost_per_token": 0,
            "output_cost_per_token": 0,
        },
    }
    if temperature != "absent":
        options["temperature"] = temperature
    return RouteRequest(
        agent="terminus-2",
        route="local",
        model="openai/cb-qwen36-35b-a3b-q4km-c64k",
        base_url=LOCAL_URL,
        api_key_name="CB_LOCAL_DUMMY",
        api_key_value="dummy",
        kwargs=options,
    )


def refused(request: RouteRequest, match: str) -> None:
    with pytest.raises(RouteError, match=match):
        check_route(request)


def label(value: object) -> str:
    return repr(value)


# ------------------------------------------------------------------------------- the table


def test_every_priced_model_has_a_sampling_decision_and_the_table_names_no_stranger() -> None:
    priced = set(load_price_table(REPO / "configs" / "pricing.toml").model_ids)
    assert priced <= set(PAID_SAMPLING), sorted(priced - set(PAID_SAMPLING))
    assert set(PAID_SAMPLING) <= priced, sorted(set(PAID_SAMPLING) - priced)
    assert set(PAID_SAMPLING.values()) == {"none", "default", "range"}


def test_the_table_says_what_the_api_reference_says_about_each_class() -> None:
    assert {m: PAID_SAMPLING[m] for m in REMOVED} == dict.fromkeys(REMOVED, "none")
    assert {m: PAID_SAMPLING[m] for m in DEFAULT_ONLY} == dict.fromkeys(DEFAULT_ONLY, "default")
    assert {m: PAID_SAMPLING[m] for m in IN_RANGE} == dict.fromkeys(IN_RANGE, "range")
    assert set(REMOVED) | set(DEFAULT_ONLY) | set(IN_RANGE) == set(PAID_SAMPLING)
    assert DEFAULT_TEMPERATURE == 1.0 and PROVIDER_DEFAULT == "provider-default"
    assert PAID_TEMPERATURE_MAX == 1.0
    assert not set(UNKNOWN) & set(PAID_SAMPLING)


def test_the_table_cannot_be_changed_from_outside() -> None:
    with pytest.raises(TypeError):
        PAID_SAMPLING["claude-opus-5-5"] = "any"  # type: ignore[index]


# ----------------------------------------------------------------------------- gateway: no temperature


@pytest.mark.parametrize("model", [*REMOVED, *DEFAULT_ONLY, *IN_RANGE, *UNKNOWN])
@pytest.mark.parametrize("temperature", NOT_SENT, ids=label)
def test_a_condition_that_sends_no_temperature_is_accepted_for_every_model(
    model: str, temperature: object
) -> None:
    check_route(paid(model, temperature))


# -------------------------------------------------------------------- gateway: a number, by class


@pytest.mark.parametrize("model", REMOVED)
@pytest.mark.parametrize("temperature", [*THE_DEFAULT, *OTHER_NUMBERS], ids=label)
def test_a_model_that_removed_sampling_takes_no_number_at_all_not_even_the_default(
    model: str, temperature: object
) -> None:
    refused(paid(model, temperature), "removed temperature, top_p and top_k")


@pytest.mark.parametrize("model", DEFAULT_ONLY)
@pytest.mark.parametrize("temperature", THE_DEFAULT, ids=label)
def test_sonnet_and_haiku_5_5_take_the_default_temperature(model: str, temperature: object) -> None:
    check_route(paid(model, temperature))


@pytest.mark.parametrize("model", DEFAULT_ONLY)
@pytest.mark.parametrize("temperature", OTHER_NUMBERS, ids=label)
def test_sonnet_and_haiku_5_5_reject_every_other_value(model: str, temperature: object) -> None:
    refused(paid(model, temperature), "accepts only the default temperature")


@pytest.mark.parametrize("model", IN_RANGE)
@pytest.mark.parametrize("temperature", [*THE_DEFAULT, *BELOW_DEFAULT], ids=label)
def test_the_older_models_still_take_any_value_of_the_apis_range(
    model: str, temperature: object
) -> None:
    check_route(paid(model, temperature))


@pytest.mark.parametrize("model", IN_RANGE)
@pytest.mark.parametrize("temperature", ABOVE_THE_API_RANGE, ids=label)
def test_the_older_models_do_not_take_a_value_the_api_would_reject_as_out_of_range(
    model: str, temperature: object
) -> None:
    """The spec's 0 to 2 is an OpenAI-style range; the Claude API takes 0.0 to 1.0 on every model."""
    refused(paid(model, temperature), "takes a temperature from 0 to 1.0")


@pytest.mark.parametrize("model", UNKNOWN)
@pytest.mark.parametrize("temperature", [*THE_DEFAULT, *OTHER_NUMBERS], ids=label)
def test_a_model_that_is_not_in_the_table_takes_no_number(model: str, temperature: object) -> None:
    refused(paid(model, temperature), "not in the table of models that take a sampling")


@pytest.mark.parametrize("model", [*REMOVED, *DEFAULT_ONLY, *IN_RANGE, *UNKNOWN])
@pytest.mark.parametrize("temperature", NOT_NUMBERS, ids=label)
def test_what_is_not_a_number_of_the_spec_range_is_refused_for_every_model(
    model: str, temperature: object
) -> None:
    refused(paid(model, temperature), r"is not a number from 0 to 1\.0 \(the Claude API range\)")


def test_every_refusal_names_the_way_out() -> None:
    for model, value in (("claude-opus-5-5", 0.5), ("claude-sonnet-5-5", 0.5), ("claude-x", 1.0)):
        with pytest.raises(RouteError) as raised:
            check_route(paid(model, value))
        assert f'sampling.temperature = "{PROVIDER_DEFAULT}"' in str(raised.value)
    with pytest.raises(RouteError) as raised:
        check_route(paid("claude-opus-5-5", "hot"))
    assert PROVIDER_DEFAULT in str(raised.value)


def test_the_model_must_be_an_anthropic_id_for_the_table_to_say_anything() -> None:
    request = paid("claude-opus-5-5", 0.5)
    refused(
        RouteRequest(
            agent=request.agent,
            route=request.route,
            model="claude-sonnet-4-6",  # no anthropic/ prefix
            base_url=request.base_url,
            api_key_name=request.api_key_name,
            kwargs=request.kwargs,
        ),
        "anthropic/<model>",
    )


# ------------------------------------------------------------ gateway: top_p, top_k and friends


@pytest.mark.parametrize("model", ["claude-opus-5-5", *DEFAULT_ONLY, "claude-sonnet-4-6"])
@pytest.mark.parametrize("name", ["top_p", "top_k", "temperature", "stop_sequences"])
def test_no_sampling_parameter_can_travel_in_llm_call_kwargs_for_any_model(
    model: str, name: str
) -> None:
    refused(paid(model, llm_call_kwargs={"max_tokens": 10, name: 1}), "only max_tokens and seed")


@pytest.mark.parametrize("name", ["top_p", "top_k"])
def test_top_p_and_top_k_are_not_agent_options_of_the_paid_route(name: str) -> None:
    refused(paid("claude-sonnet-5-5", **{name: "1"}), "not allowed on a gateway condition")


# ----------------------------------------------------------------------------------- local route


@pytest.mark.parametrize("temperature", [1.0, 0, 2, 0.5, "0.5", "1"], ids=label)
def test_the_local_route_takes_an_explicit_number(temperature: object) -> None:
    check_route(local(temperature))


@pytest.mark.parametrize("temperature", ["absent", None, *NOT_NUMBERS], ids=label)
def test_the_local_route_never_leaves_the_temperature_to_a_default(temperature: object) -> None:
    refused(local(temperature), "explicit sampling temperature between 0 and 2")


def test_the_local_refusal_says_that_the_word_is_for_the_gateway_route() -> None:
    refused(local("absent"), re.escape(f'"{PROVIDER_DEFAULT}" is for the gateway route only'))


# ---------------------------------------------------------------- the last look at the document


def document(model: str, **kwargs: object) -> dict[str, object]:
    options = {
        "llm_call_kwargs": {"max_tokens": 4096},
        "record_terminal_session": False,
        "session_id_headers": ["X-Session-ID"],
        **kwargs,
    }
    entry = {
        "name": "terminus-2",
        "model_name": f"anthropic/{model}",
        "model_api_key_name": "CB_GATEWAY_TOKEN",
        "base_url": GATEWAY_URL,
        "kwargs": options,
    }
    return {"agents": [entry]}


def look(config: dict[str, object]) -> None:
    check_harbor_config(config, ["gateway"], DEFAULT_ROUTE_POLICY, declared_urls=[GATEWAY_URL])


def test_the_document_handed_to_harbor_is_checked_for_the_temperature_again() -> None:
    look(document("claude-opus-5-5"))  # no temperature: fine
    look(document("claude-sonnet-5-5", temperature=1.0))
    with pytest.raises(RouteError, match="removed temperature"):
        look(document("claude-opus-5-5", temperature=0.5))
    with pytest.raises(RouteError, match="accepts only the default temperature"):
        look(document("claude-haiku-5-5", temperature=0.2))
    with pytest.raises(RouteError, match="not in the table"):
        look(document("claude-future-9", temperature=1.0))


def test_the_document_handed_to_harbor_is_checked_for_its_options_again() -> None:
    for name in ("extra_env", "llm_backend", "use_responses_api", "max_thinking_tokens", "x"):
        with pytest.raises(RouteError, match="not allowed on a gateway condition"):
            look(document("claude-opus-5-5", **{name: "1"}))


def test_a_local_document_is_not_held_to_the_paid_rules() -> None:
    config = {
        "agents": [
            {
                "name": "terminus-2",
                "model_name": "openai/cb-qwen36-35b-a3b-q4km-c64k",
                "model_api_key_name": "CB_LOCAL_DUMMY",
                "base_url": LOCAL_URL,
                "kwargs": {"temperature": 1.0, "extra_env": {"A": "b"}},
            }
        ]
    }
    check_harbor_config(config, ["local"], DEFAULT_ROUTE_POLICY, declared_urls=[LOCAL_URL])

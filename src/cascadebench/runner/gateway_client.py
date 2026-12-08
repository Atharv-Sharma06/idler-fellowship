"""The runner's side of the spend-bounding gateway (``cascadebench.gateway``, docs/GATEWAY.md).

The gateway holds the real key, reserves each request's worst case on the ledger and refuses
what it cannot afford.  The runner never duplicates any of that.  It only

* (a) checks, before every batch that has ``gateway`` conditions, that the gateway is running,
  not halted, tied to this ledger and experiment, and has room under its ceiling
  (:meth:`GatewayClient.attest`),
* (b) hands the launcher a :class:`~cascadebench.harbor.launcher.GatewayAttestation` so that Harbor
  receives the gateway's per-run token (never the provider key), and
* (c) after the batch, reads the gateway's status document and request log to attribute refusals
  and cost to trials by their **session key** (:func:`summarize_session`).

**One source of truth.**  Readiness comes from the gateway's own status document
(:func:`cascadebench.gateway.status.collect_status`, schema version 1, docs/GATEWAY.md 10.1): the
runner builds no second readiness logic.  The document is read through the Python function, which
touches no network and never reads the key or the token.  Anything that does not match schema
version 1 (another version, a missing key, a value of the wrong type) is refused: a status the
runner cannot read exactly is a status it cannot trust.

**Fails closed.**  :class:`PackageGatewayClient` imports ``cascadebench.gateway`` lazily; if the
package cannot be imported or used, or anything about the gateway is not as required, every
check ends in :class:`GatewayUnavailable` ("gateway not available: ...") and nothing is launched.
The interface is small on purpose (:class:`GatewayClient`) so a test can replace it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final, Protocol

from cascadebench.harbor.launcher import GatewayAttestation, PaidJobRefusedError, read_gateway_token
from cascadebench.harbor.outcomes import ACCOUNT_ERROR_CODES
from cascadebench.harbor.routes import parse_loopback_url
from cascadebench.runner.preflight import RoutePreflightError

__all__ = [
    "STATUS_SCHEMA_VERSION",
    "GatewayClient",
    "GatewayReport",
    "GatewayUnavailable",
    "PackageGatewayClient",
    "SessionSummary",
    "summarize_session",
    "trial_session_key",
    "validate_status",
]

#: The only version of the status document this runner reads (docs/GATEWAY.md 10.1).
STATUS_SCHEMA_VERSION: Final = 1

_LOOPBACK_HOSTS: Final = ("127.0.0.1", "::1", "localhost")

# key -> (types allowed, whether None is allowed)
_REQUIRED_STATUS: Final[dict[str, tuple[type | tuple[type, ...], bool]]] = {
    "experiment": (str, False),
    "ready": (bool, False),
    "not_ready_reasons": (list, False),
    "warnings": (list, False),
    "running": (bool, False),
    "gateway": (dict, True),
    "halted": (bool, False),
    "halt_reason": (str, True),
    "ceiling_usd": (str, False),
    "spent_usd": (str, True),
    "reserved_usd": (str, True),
    "available_under_ceiling_usd": (str, True),
    "authorization_usd": (str, True),
    "per_session_cap_usd": (str, True),
    "limits": (dict, False),
    "sessions": (dict, False),
    "sessions_refused_for_cap": (list, False),
    "ledger": (dict, False),
    "log": (dict, False),
}


class GatewayUnavailable(RoutePreflightError):
    """The gateway cannot be used: ``gateway not available: <why>``."""

    def __init__(self, why: str) -> None:
        super().__init__(f"gateway not available: {why}")


@dataclass(frozen=True)
class GatewayReport:
    """What a successful check of the gateway found.

    ``status`` is a small, JSON-ready extract of the status document that was read (it goes into
    the batch manifest): the schema version, the time of the reading, the session and the
    figures the decision rested on.
    """

    attestation: GatewayAttestation
    halted: bool
    ceiling_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal
    available_under_ceiling_usd: Decimal
    authorization_usd: Decimal | None
    request_log: Path | None
    per_session_cap_usd: Decimal | None = None
    warnings: tuple[str, ...] = ()
    status: Mapping[str, Any] = field(default_factory=dict)


class GatewayClient(Protocol):
    """What the runner needs of the gateway; see :class:`PackageGatewayClient`."""

    def attest(
        self,
        config_path: Path,
        *,
        base_url: str,
        experiment: str,
        ledger: Path | None,
    ) -> GatewayReport:
        """Check the running gateway; raise :class:`GatewayUnavailable` unless it can take requests."""
        ...

    def status(self, config_path: Path) -> Mapping[str, Any]:
        """The validated status document (schema version 1), whatever its readiness."""
        ...

    def request_log(self, config_path: Path) -> list[dict[str, Any]]:
        """The parsed lines of the gateway's request log (empty when there is none)."""
        ...


def _decimal(value: Any, what: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise GatewayUnavailable(f"its status has no usable {what} ({value!r})") from exc
    if not number.is_finite():
        raise GatewayUnavailable(f"its status has no usable {what} ({value!r})")
    return number


def validate_status(document: Any) -> dict[str, Any]:
    """Return ``document`` if it is a status document of schema version 1, else refuse.

    Checks the version (an exact integer ``1``) and that every key the runner reads is present
    with the documented type; it checks nothing about *readiness* (that is the document's own
    ``ready``).  Extra keys are fine: the schema only ever adds keys within a version.

    Raises:
        GatewayUnavailable: Not a mapping, another schema version, or a key missing or mistyped.
    """
    if not isinstance(document, Mapping):
        raise GatewayUnavailable("its status is not a JSON object")
    version = document.get("schema_version")
    if type(version) is not int or version != STATUS_SCHEMA_VERSION:
        raise GatewayUnavailable(
            f"its status document has schema version {version!r}; this runner reads version"
            f" {STATUS_SCHEMA_VERSION} only (docs/GATEWAY.md 10.1)"
        )
    for key, (kinds, nullable) in _REQUIRED_STATUS.items():
        if key not in document:
            raise GatewayUnavailable(
                f"its status document lacks {key!r} (schema version {STATUS_SCHEMA_VERSION})"
            )
        value = document[key]
        if value is None and nullable:
            continue
        if not isinstance(value, kinds) or (kinds is not bool and isinstance(value, bool)):
            raise GatewayUnavailable(
                f"its status document has an unusable {key!r} ({type(value).__name__})"
            )
    return dict(document)


class PackageGatewayClient:
    """The client built on ``cascadebench.gateway`` (its configuration and status document).

    Every failure, including an import error of the package, is :class:`GatewayUnavailable`.
    """

    def _config(self, config_path: Path) -> Any:
        try:
            from cascadebench.gateway.config import load_config
        except Exception as exc:
            raise GatewayUnavailable(
                f"the package cascadebench.gateway cannot be used ({type(exc).__name__}: {exc})"
            ) from exc
        try:
            return load_config(config_path)
        except Exception as exc:
            raise GatewayUnavailable(
                f"its configuration {config_path} is unusable ({type(exc).__name__}: {exc})"
            ) from exc

    def _status(self, config: Any) -> dict[str, Any]:
        try:
            from cascadebench.gateway.status import collect_status

            document = collect_status(config)
        except Exception as exc:
            raise GatewayUnavailable(
                f"its status cannot be read ({type(exc).__name__}: {exc})"
            ) from exc
        return validate_status(document)

    def status(self, config_path: Path) -> Mapping[str, Any]:
        """The validated status document of the gateway configured in ``config_path``."""
        return self._status(self._config(config_path))

    def attest(
        self,
        config_path: Path,
        *,
        base_url: str,
        experiment: str,
        ledger: Path | None,
    ) -> GatewayReport:
        """Check that the gateway of ``config_path`` is running, ready and ours; see the module."""
        config = self._config(config_path)
        status = self._status(config)
        if status["experiment"] != experiment:
            raise GatewayUnavailable(
                f"the gateway serves experiment {status['experiment']!r}, this run is"
                f" {experiment!r}"
            )
        if status["halted"]:
            raise GatewayUnavailable(
                f"it is halted ({status.get('halt_reason')}; halted.json); a person must look at it"
                " and restart it"
            )
        if not status["running"]:
            raise GatewayUnavailable(
                f"no gateway is running for {experiment!r} (start it with"
                " `cb gateway serve --config ...`)"
            )
        if not status["ready"]:
            reasons = "; ".join(str(reason) for reason in status["not_ready_reasons"])
            raise GatewayUnavailable(f"it is not ready: {reasons or 'no reason given'}")
        info = status["gateway"]
        if not isinstance(info, Mapping):
            raise GatewayUnavailable("it is running but has no status file (gateway.json)")
        url = parse_loopback_url(base_url, what="gateway", paths=("",))
        if info.get("port") != url.port or info.get("host") not in _LOOPBACK_HOSTS:
            raise GatewayUnavailable(
                f"the running gateway listens on {info.get('host')}:{info.get('port')}, but the"
                f" condition points at {base_url}"
            )
        if ledger is not None and Path(str(info.get("ledger"))).resolve() != ledger.resolve():
            raise GatewayUnavailable(
                f"the running gateway uses the ledger {info.get('ledger')}, this run was given"
                f" {ledger}"
            )
        # Every limit below is the RUNNING gateway's own (the status document takes it from what
        # the process recorded when it started, not from the configuration file, which may have
        # been edited since; a difference between the two makes the document "not ready" above).
        limits = status["limits"].get("enforced")
        if not isinstance(limits, Mapping):
            raise GatewayUnavailable("its status document does not say which limits it enforces")
        if status["per_session_cap_usd"] is None:
            raise GatewayUnavailable(
                "it has no per_session_cap_usd: one trial could use the whole ceiling"
                " (docs/GATEWAY.md 5.8)"
            )
        if limits.get("halt_on_account_error") is not True:
            raise GatewayUnavailable(
                "the running gateway has halt_on_account_error = false: a provider account error"
                " (spend limit, empty balance, rejected key) would not stop the run"
            )
        token_file = Path(str(info.get("token_file")))
        try:
            read_gateway_token(token_file)
        except PaidJobRefusedError as exc:
            raise GatewayUnavailable(str(exc)) from exc
        available = _decimal(status["available_under_ceiling_usd"], "available_under_ceiling_usd")
        authorization = status.get("authorization_usd")
        warnings = [str(w) for w in status["warnings"]]
        if limits.get("max_uncertain_spend_usd") is None:
            warnings.append(
                "no max_uncertain_spend_usd: spend booked for requests whose billing could not be"
                " established is not bounded separately"
            )
        attestation = GatewayAttestation(
            base_url=url.origin,
            experiment=experiment,
            ledger=str(info.get("ledger")),
            session=str(info.get("session")),
            token_file=token_file,
            checked_at=datetime.now(UTC),
            available_under_ceiling_usd=str(available),
        )
        return GatewayReport(
            attestation=attestation,
            halted=False,
            ceiling_usd=_decimal(status["ceiling_usd"], "ceiling_usd"),
            spent_usd=_decimal(status["spent_usd"], "spent_usd"),
            reserved_usd=_decimal(status["reserved_usd"], "reserved_usd"),
            available_under_ceiling_usd=available,
            authorization_usd=None
            if authorization is None
            else _decimal(authorization, "authorization_usd"),
            request_log=Path(config.request_log_path),
            per_session_cap_usd=_decimal(status["per_session_cap_usd"], "per_session_cap_usd"),
            warnings=tuple(warnings),
            status={
                "schema_version": STATUS_SCHEMA_VERSION,
                "generated_at": status.get("generated_at"),
                "gateway_session": info.get("session"),
                "ready": True,
                "available_under_ceiling_usd": str(available),
                "per_session_cap_usd": status["per_session_cap_usd"],
                "limits_source": status["limits"].get("source"),
                "log_lines": (status["log"] or {}).get("lines"),
            },
        )

    def request_log(self, config_path: Path) -> list[dict[str, Any]]:
        """The gateway's request log, parsed (lines that are not JSON objects are skipped)."""
        config = self._config(config_path)
        path = Path(config.request_log_path)
        rows: list[dict[str, Any]] = []
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return rows
        except OSError as exc:
            raise GatewayUnavailable(f"its request log {path} cannot be read ({exc})") from exc
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows


@dataclass(frozen=True)
class SessionSummary:
    """What the gateway's log says about one trial (one session key).

    Attributes:
        n_requests: Requests of the trial that reached the gateway.
        refusals: The distinct refusal codes, in order of first appearance.
        booked_usd: What the gateway booked as spent for the trial (exact).
        known: Whether the log has any line for the session key.
        final_refusals: The refusal codes that no retry can change (HTTP 401 and the like, and
            the provider account error), in order of first appearance.
        key: The session key the lines were looked up under.
    """

    n_requests: int
    refusals: tuple[str, ...]
    booked_usd: Decimal
    known: bool
    final_refusals: tuple[str, ...] = ()
    key: str | None = None


def trial_session_key(session_id: str | None) -> str | None:
    """The gateway's cost-cap key of a trial's recorded session id.

    The gateway charges ``<id>``, ``<id>-cont-<n>`` and ``<id>-summarization-<n>-<kind>`` (the
    ids Terminus-2 derives from a trial's id) to one key, ``<id>``; the function is the
    gateway's own (``cascadebench.gateway.request.session_key``), so the two cannot disagree.
    ``None`` for no id.
    """
    if not session_id:
        return None
    try:
        from cascadebench.gateway.request import session_key
    except Exception:
        return session_id
    return session_key(session_id)


def _is_final_refusal(row: Mapping[str, Any], code: str) -> bool:
    if code in ACCOUNT_ERROR_CODES:
        return True
    status = row.get("status")
    if status == 401:
        return True
    return row.get("outcome") == "refused" and status not in (None, 429)


def summarize_session(rows: Iterable[Mapping[str, Any]], session_id: str | None) -> SessionSummary:
    """Pick the log lines of the trial with ``session_id`` and add them up.

    Lines are attributed by ``session_key``, not by ``client_session``: a trial's summarisation
    and continuation calls carry other client sessions (``<id>-summarization-...``,
    ``<id>-cont-<n>``) but the same key.  ``refusals`` are every refusal code of the trial (a
    transient one the client retried through included); ``final_refusals`` only those that no
    retry can change.
    """
    key = trial_session_key(session_id)
    if key is None:
        return SessionSummary(0, (), Decimal(0), False)
    n = 0
    codes: list[str] = []
    final: list[str] = []
    booked = Decimal(0)
    for row in rows:
        if row.get("session_key") != key:
            continue
        n += 1
        code = row.get("refusal")
        if isinstance(code, str) and code:
            if code not in codes:
                codes.append(code)
            if _is_final_refusal(row, code) and code not in final:
                final.append(code)
        value = row.get("booked_usd")
        if isinstance(value, str):
            try:
                booked += Decimal(value)
            except InvalidOperation:
                continue
    return SessionSummary(n, tuple(codes), booked, n > 0, tuple(final), key)

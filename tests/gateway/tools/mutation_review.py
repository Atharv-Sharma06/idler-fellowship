"""Mutation review of the gateway and of the budget primitive: break the code, expect a red suite.

Run from the repository root with the project environment::

    python tests/gateway/tools/mutation_review.py [--only NAME] [--jobs N]

Unlike ``mutation_check.py`` (which edits the real source files in place and restores them), this
tool works on a COPY of ``src/cascadebench`` and ``configs`` under ``.scratch/gwrev/mut`` and puts
it first on ``PYTHONPATH``; the repository itself is never touched, so other people's work in the
same checkout cannot be broken by an interrupted run.  ``--jobs N`` runs N mutations at a time,
each worker with its own copy of the source and its own temporary directory.  Each mutation
changes one place, runs the
gateway, budget and review-gateway suites with ``-x`` (stop at the first failure), and reports

* ``killed``    a test failed: the suite notices the breakage,
* ``SURVIVED``  every test passed: a missing test (or an equivalent mutant, which the table says),
* ``SKIPPED``   the code to mutate was not found (the tool is stale: fix it).

The result of the review is recorded in docs/reviews/gateway_review.md.  Exit status: the number
of survivors that are not marked ``equivalent``.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path.cwd()
WORK = ROOT / ".scratch" / "gwrev" / "mut"
SUITES = [
    "tests/gateway",
    "tests/budget",
    "tests/review/test_review_gateway_spend.py",
    "tests/review/test_review_gateway_accounting.py",
    "tests/review/test_review_gateway_availability.py",
    "tests/review/test_review_gateway_secrets.py",
    "tests/review/test_review_gateway_bounds.py",
    "tests/review/test_review_gateway_crash.py",
    # the independent review of 2026-12-08 (I01 to I08): its own tests, and the tests of the
    # pieces outside tests/gateway that its findings touch (the Compose check, the preflight and
    # the attestation).  The reviewer's controls file is left out: it has the owner-guide check
    # (I03), which is about a document and which the mutants cannot reach.
    "tests/review/test_review_gateway_indep_accounting.py",
    "tests/review/test_review_gateway_indep_runtime.py",
    "tests/harbor/test_harbor_task_isolation.py",
    "tests/runner/test_runner_gateway_setup.py",
    "tests/runner/test_runner_gateway_client.py",
    # the second independent review (R2-F1 to R2-F4 and its observations): its own tests (the
    # killers of the six mutants that survived the first suites are in accounting, ledger and
    # mutants), and the tests of the temperature rule and of the agent options of a paid condition
    # (the route check, the last look at Harbor's document, the spec).
    "tests/review/test_review_gateway_indep2_accounting.py",
    "tests/review/test_review_gateway_indep2_ledger.py",
    "tests/review/test_review_gateway_indep2_mutants.py",
    "tests/review/test_review_gateway_indep2_controls.py",
    "tests/harbor/test_harbor_paid_sampling.py",
    "tests/harbor/test_harbor_routes.py",
    "tests/runner/test_runner_paid_sampling.py",
]
G = "gateway"
B = "budget"
XDIST_WORKERS = 2


@dataclass(frozen=True)
class Mutation:
    name: str
    package: str
    file: str
    old: str
    new: str
    equivalent: bool = False  # a change that cannot alter any behaviour (documented as such)


M = Mutation
MUTATIONS: list[Mutation] = [
    # ---------------------------------------------------------------- the budget primitive
    M(
        "ceiling check removed",
        B,
        "ceiling.py",
        "    if exact_add(committed, amount) > limit:",
        "    if False:",
    ),
    M(
        "ceiling is inclusive (>= instead of >)",
        B,
        "ceiling.py",
        "    if exact_add(committed, amount) > limit:",
        "    if exact_add(committed, amount) >= limit:",
    ),
    M(
        "ceiling ignores open reservations",
        B,
        "ceiling.py",
        "    committed = exact_add(total.spent, total.reserved)",
        "    committed = total.spent",
    ),
    M(
        "authorization boundary is exclusive",
        B,
        "ceiling.py",
        "    elif amount > mine.headroom:",
        "    elif amount >= mine.headroom:",
    ),
    M(
        "grant boundary is exclusive",
        B,
        "ceiling.py",
        "    if amount > total.available:",
        "    if amount >= total.available:",
    ),
    M(
        "group limit boundary is exclusive",
        B,
        "ceiling.py",
        "        if exact_add(held.committed, new) > group.limit:",
        "        if exact_add(held.committed, new) >= group.limit:",
    ),
    M(
        "group limit ignores reservations",
        B,
        "ceiling.py",
        "        if exact_add(held.committed, new) > group.limit:",
        "        if exact_add(held.spent, new) > group.limit:",
    ),
    M(
        "group totals ignore spend",
        B,
        "ceiling.py",
        "        spent = exact_add(spent, balance.spent)",
        "        spent = spent",
    ),
    M(
        "group totals ignore other experiments' separation",
        B,
        "ceiling.py",
        "        if name != experiment or not includes(unit):",
        "        if not includes(unit):",
    ),
    M(
        "group contention is never transient",
        B,
        "ceiling.py",
        "            transient = transient and exact_add(held.spent, new) <= group.limit",
        "            transient = False",
    ),
    M(
        "everything is transient",
        B,
        "ceiling.py",
        "            transient=transient and not _FINAL_KINDS.intersection(kinds),",
        "            transient=True,",
    ),
    M("a zero ceiling is accepted", B, "ceiling.py", "    if limit <= 0:", "    if False:"),
    # ------------------------------------------------------------------ admission and app
    M(
        "per-session cap never applied",
        G,
        "admission.py",
        "        cap = self._cfg.per_session_cap_usd\n",
        "        cap = None\n",
    ),
    M(
        "every session shares one cap",
        G,
        "admission.py",
        '    return unit.startswith(UNIT_PREFIX) and unit.rsplit("/", 1)[-1] == part',
        "    return unit.startswith(UNIT_PREFIX)",
    ),
    M(
        "trial ids of Terminus-2 are not normalised",
        G,
        "request.py",
        "    root = _SESSION_SUFFIX.split(client_session, maxsplit=1)[0]",
        "    root = client_session",
    ),
    M(
        "session cap refusal reported as a ceiling refusal",
        G,
        "admission.py",
        '    if "grant_exhausted" not in kinds and denied.groups:',
        "    if False:",
    ),
    M(
        "recovery releases instead of booking",
        G,
        "admission.py",
        "        self._ledger.append_many(bodies)\n        return [\n            RecoveredUnit(",
        "        self._ledger.release(experiment=self._cfg.experiment, units=list(victims), reason='x')\n        return [\n            RecoveredUnit(",
    ),
    M(
        "uncertain billing is released",
        G,
        "app.py",
        '                self._in_ledger(self.controller.settle_assumed, ticket, reason=reason)\n            )\n        except SettlementFailed:\n            self.halt("the ledger could not record a settlement")\n            record["reason"] = f"{reason}; settlement failed',
        '                self._in_ledger(self.controller.release_unbilled, ticket, reason=reason)\n            )\n        except SettlementFailed:\n            self.halt("the ledger could not record a settlement")\n            record["reason"] = f"{reason}; settlement failed',
    ),
    M(
        "per-request cap is exclusive",
        G,
        "app.py",
        "            if worst > self.config.per_request_cap_usd:",
        "            if worst >= self.config.per_request_cap_usd:",
    ),
    M(
        "prompt above the bound is not an anomaly at equality (>=)",
        G,
        "app.py",
        "        if usage.prompt_tokens > ticket.input_bound:",
        "        if usage.prompt_tokens >= ticket.input_bound:",
    ),
    M(
        "output at max_tokens is an anomaly (>=)",
        G,
        "app.py",
        "        if usage.output_tokens > ticket.max_tokens:",
        "        if usage.output_tokens >= ticket.max_tokens:",
    ),
    M(
        "cost equal to the reservation is an anomaly (>=)",
        G,
        "app.py",
        "        if actual.cost > ticket.reserved:",
        "        if actual.cost >= ticket.reserved:",
    ),
    M(
        "unmodelled usage ignored",
        G,
        "app.py",
        "            if actual.unmodelled:\n                settlement",
        "            if False:\n                settlement",
    ),
    M(
        "a provider 401 or 403 does not halt",
        G,
        "app.py",
        "        if config.halt_on_account_error and status in (401, 403):",
        "        if False:",
    ),
    M(
        "the spend-limit message does not halt",
        G,
        "app.py",
        "    if _ACCOUNT_LIMIT.search(_provider_message(body)):",
        "    if False:",
    ),
    M(
        "the tier spend cap (error code) does not halt",
        G,
        "app.py",
        "    if code in _ACCOUNT_ERROR_CODES:",
        "    if False:",
    ),
    M(
        "phantom spend is never bounded",
        G,
        "app.py",
        "        if limit is not None and self._uncertain_booked > limit:",
        "        if False:",
    ),
    M(
        "a null cache split is priced at the 5-minute rate",
        G,
        "bounds.py",
        '    if api_usage.get("cache_creation") is None and type(written) is int and written > 0:',
        '    if "cache_creation" not in api_usage and type(written) is int and written > 0:',
    ),
    M(
        "a start does not wait for a status probe",
        G,
        "server.py",
        "    lock = FileLock(str(config.lock_path), timeout=_LOCK_WAIT_S)",
        "    lock = FileLock(str(config.lock_path), timeout=0)",
    ),
    M(
        "a busy ledger is waited for by status",
        G,
        "status.py",
        "        else Ledger(config.ledger, lock_timeout_s=min(config.ledger_lock_timeout_s, lock_timeout_s))",
        "        else Ledger(config.ledger, lock_timeout_s=config.ledger_lock_timeout_s)",
    ),
    M(
        "the account-error log marker is dropped",
        G,
        "app.py",
        '            record["refusal"] = ACCOUNT_ERROR_CODE\n        elif',
        "            pass\n        elif",
    ),
    M(
        "a plain ceiling is not validated",
        B,
        "ledger.py",
        "        limit = validate_ceiling(ceiling)\n        reservation = Reservation(",
        "        limit = ceiling\n        reservation = Reservation(",
        equivalent=True,  # check_reservation validates the ceiling again, before anything is written
    ),
    M(
        "serve and verify do not warn about a missing cap",
        G,
        "admission.py",
        "        if cfg.per_session_cap_usd is None:\n            warnings.append(",
        "        if False:\n            warnings.append(",
    ),
    M(
        "unbilled errors need no provider error body",
        G,
        "app.py",
        "        if status in config.unbilled_error_statuses and _provider_error(body):",
        "        if status in config.unbilled_error_statuses:",
    ),
    M(
        "a stream without final output tokens is trusted",
        G,
        "app.py",
        '        if "output_tokens" not in self.final_usage:',
        "        if False:",
    ),
    M(
        "the cap refusal is not recorded",
        G,
        "app.py",
        '        if refusal.code == "session_cap_exceeded":\n            self._note_cap_refusal(record, refusal)',
        "        if False:\n            self._note_cap_refusal(record, refusal)",
    ),
    M(
        "unauthenticated paths are logged",
        G,
        "app.py",
        "        except Refusal:\n            # Anybody who can reach the loopback port",
        "        except ZeroDivisionError:\n            # Anybody who can reach the loopback port",
    ),
    M(
        "the halt is not persisted",
        G,
        "app.py",
        "            record_halt(self.config, reason=self.state.halted, session=self.controller.session)",
        "            pass",
    ),
    M(
        "stale prices are accepted per request",
        G,
        "app.py",
        "            self.controller.check_prices_fresh()\n            await self._slot().acquire()",
        "            await self._slot().acquire()",
    ),
    M(
        "rate cap off",
        G,
        "app.py",
        "        if len(window) >= self.config.max_requests_per_minute:",
        "        if False:",
    ),
    M(
        "token compared with ==",
        G,
        "app.py",
        '        if presented is None or not hmac.compare_digest(\n            presented.encode("utf-8", "replace"), self._token\n        ):',
        '        if presented is None or presented.encode("utf-8", "replace") != self._token:',
    ),
    M(
        "token check bypassed",
        G,
        "app.py",
        "        if presented is None or not hmac.compare_digest(",
        "        if False and not hmac.compare_digest(",
    ),
    M(
        "provider headers all passed through",
        G,
        "app.py",
        "        for name in FORWARDED_RESPONSE_HEADERS:\n            value = upstream_headers.get(name)\n            if value is not None:\n                passed[name] = self.scrubber.text(value)",
        "        for name, value in upstream_headers.items():\n            passed[name] = value",
    ),
    # ----------------------------------------------------------------------- bounds, request
    M(
        "worst case without the margin multiplier",
        G,
        "bounds.py",
        "    return canonical(exact_mul(dearest, multiplier))",
        "    return canonical(dearest)",
    ),
    M(
        "worst case without the cache-write premium",
        G,
        "bounds.py",
        "        for field in INPUT_FIELDS\n    )",
        "        for field in INPUT_FIELDS[:1]\n    )",
    ),
    M(
        "worst case without output",
        G,
        "bounds.py",
        "prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=max_tokens)).upper",
        "prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=0)).upper",
    ),
    M(
        "output_config bytes not added to the bound",
        G,
        "bounds.py",
        "    from_count = inflated + margin_tokens + max(0, extra_tokens)",
        "    from_count = inflated + margin_tokens",
    ),
    M(
        "unknown usage fields ignored",
        G,
        "bounds.py",
        '    if extra_keys:\n        unmodelled.append(f"usage fields {extra_keys[:5]}")',
        '    if False:\n        unmodelled.append(f"usage fields {extra_keys[:5]}")',
    ),
    M(
        "US inference multiplier not applied",
        G,
        "bounds.py",
        '    if geo == "us":\n        cost = exact_mul(cost, _US_GEO_MULTIPLIER)',
        "    if False:\n        cost = exact_mul(cost, _US_GEO_MULTIPLIER)",
    ),
    M(
        "another model answering is the same model",
        G,
        "bounds.py",
        "    if answered == requested:\n        return True",
        "    return True",
    ),
    M(
        "content blocks are not checked",
        G,
        "request.py",
        '        if "content" in message:\n            images += _check_blocks(message["content"], "a message", allowed_blocks)',
        "        pass",
    ),
    M(
        "images need no inline source",
        G,
        "request.py",
        '            if not (isinstance(source, dict) and source.get("type") == "base64"):',
        "            if False:",
    ),
    M(
        "documents of any source accepted",
        G,
        "request.py",
        '            if not isinstance(source, dict) or source.get("type") not in ("text", "content"):',
        "            if False:",
    ),
    M(
        "fast mode accepted",
        G,
        "request.py",
        '    "speed": "fast mode has prices the table does not model",\n',
        "",
        equivalent=True,  # the allow-list still refuses the field; only the message differs
    ),
    M(
        "model allow-list ignored",
        G,
        "request.py",
        "    if canonical not in config.models:",
        "    if False:",
    ),
    M(
        "max_tokens limit is exclusive",
        G,
        "request.py",
        "    if max_tokens > config.max_output_tokens:",
        "    if max_tokens >= config.max_output_tokens:",
    ),
    M(
        "max_tokens not required",
        G,
        "request.py",
        '    if "max_tokens" not in body:',
        "    if False:",
    ),
    # ----------------------------------------------------------------- config, files, server
    M(
        "a non-loopback host is accepted",
        G,
        "config.py",
        "        if not _is_loopback(self.host):",
        "        if False:",
    ),
    M(
        "the session cap may exceed the ceiling",
        G,
        "config.py",
        "            0 < self.per_session_cap_usd <= self.ceiling_usd",
        "            0 < self.per_session_cap_usd",
    ),
    M(
        "the lock lives in the run directory again",
        G,
        "config.py",
        '        real = self.ledger.resolve()\n        return real.with_name(f".{real.name}.gateway-{self.experiment}.lock")',
        '        return self.run_dir / "gateway.lock"',
    ),
    M(
        "a group-readable key file is accepted",
        G,
        "credentials.py",
        "    if mode & 0o077:",
        "    if mode & 0o007:",
    ),
    M(
        "the token file is world-readable",
        G,
        "credentials.py",
        "        os.fchmod(descriptor, 0o600)",
        "        os.fchmod(descriptor, 0o644)",
    ),
    M(
        "the scrubber does nothing",
        G,
        "credentials.py",
        '    def data(self, value: bytes) -> bytes:\n        """Return ``value`` with every known secret replaced."""\n',
        '    def data(self, value: bytes) -> bytes:\n        """Return ``value`` with every known secret replaced."""\n        return value\n',
    ),
    M(
        "the request log is world-readable",
        G,
        "reqlog.py",
        "        self._fd: int | None = os.open(path, flags, 0o600)",
        "        self._fd: int | None = os.open(path, flags, 0o644)",
    ),
    M(
        "redirects are followed",
        G,
        "upstream.py",
        "            follow_redirects=False,",
        "            follow_redirects=True,",
    ),
    M(
        "environment proxies are used",
        G,
        "upstream.py",
        "            trust_env=False,",
        "            trust_env=True,",
    ),
    M(
        "no instance lock",
        G,
        "server.py",
        "        lock.acquire()\n    except Timeout:",
        "        pass\n    except Timeout:",
    ),
    M(
        "recovery before the lock",
        G,
        "server.py",
        "            self.inspected = controller.inspect()\n            self._lock = acquire_instance_lock(self.config)",
        "            self.inspected = controller.inspect()\n            controller.recover_dead_sessions()\n            self._lock = acquire_instance_lock(self.config)",
    ),
    # ----------------------------------- cancellation (docs/GATEWAY.md 5.9, test_cancellation.py)
    M(
        "a client that leaves cancels its request (the handler awaits the task unshielded)",
        G,
        "app.py",
        "        try:\n            return await asyncio.shield(job)\n        except asyncio.CancelledError:",
        "        try:\n            return await job\n        except asyncio.CancelledError:",
    ),
    M(
        "a reservation written for a client that left is not given back",
        G,
        "app.py",
        "            future.add_done_callback(cleanup)\n            raise",
        "            raise",
    ),
    M(
        "a slot is not given back when the handler is cancelled",
        G,
        "app.py",
        "        if slot_held:\n            self._slot().release()\n        if ticket is not None:",
        "        if ticket is not None:",
    ),
    M(
        "a failure between the reservation and its task keeps the reservation",
        G,
        "app.py",
        "            if job is None:\n                self._give_back(slot_held, ticket)\n            raise",
        "            if job is None:\n                self._give_back(slot_held, None)\n            raise",
    ),
    M(
        "a settlement is cancelled with the task that waits for it (not shielded)",
        G,
        "app.py",
        "        return await asyncio.shield(self._start_settlement(record, work))",
        "        return await self._start_settlement(record, work)",
    ),
    M(
        "a request cancelled during its settlement is booked a second time",
        G,
        "app.py",
        '        if task is not None and (not task.done() or record.get("_settled")):\n            work.close()\n            return task',
        "        if False:\n            work.close()\n            return task",
    ),
    M(
        "a stop cancels a settlement under way",
        G,
        "app.py",
        "            for task in still - self._settlements:",
        "            for task in still:",
    ),
    M(
        "a stream response the handler never took is not booked",
        G,
        "app.py",
        "            job.add_done_callback(self._drop_unread_stream)\n            raise",
        "            raise",
    ),
    M(
        "a stream response never tells the gateway that the server is done with it",
        G,
        "app.py",
        "        try:\n            await super().__call__(scope, receive, send)\n        finally:\n            self.finished()",
        "        await super().__call__(scope, receive, send)",
    ),
    M(
        "a request that waited for a slot is not checked against a halt",
        G,
        "app.py",
        "            self._check_running()  # the gateway may have halted while this request waited",
        "            pass",
    ),
    M(
        "a stream response the server dropped unread is not booked",
        G,
        "app.py",
        '        if record.get("_settling") is not None:\n            return\n        self._spawn(self._close_upstream(upstream), settlement=True)',
        "        return\n        self._spawn(self._close_upstream(upstream), settlement=True)",
    ),
    # ------------------ independent review of the spend controls (docs/GATEWAY.md 16.2, I01-I08)
    M(
        "[I01] the configuration accepts a multiplier below the floor",
        G,
        "config.py",
        "        if self.worst_case_multiplier < MIN_WORST_CASE_MULTIPLIER:",
        "        if False:",
    ),
    M(
        "[I01] the reservation function accepts a multiplier below the floor",
        G,
        "bounds.py",
        "    if multiplier < MIN_WORST_CASE_MULTIPLIER:",
        "    if False:",
    ),
    M(
        "[I01] the floor is below the US-only price",
        G,
        "bounds.py",
        "MIN_WORST_CASE_MULTIPLIER: Final = _US_GEO_MULTIPLIER",
        'MIN_WORST_CASE_MULTIPLIER: Final = Decimal("1.05")',
    ),
    M(
        "[I01] a plan may assume a multiplier below the floor",
        G,
        "estimate.py",
        "        if self.worst_case_multiplier < MIN_WORST_CASE_MULTIPLIER:",
        "        if False:",
    ),
    M(
        "[I01] a plan may assume a smaller count margin than a gateway can have",
        G,
        "estimate.py",
        "        if self.count_margin_factor < 1 or self.count_margin_tokens < 0:",
        "        if False:",
    ),
    M(
        "[I01] the preflight estimates with the plan's multiplier, not the gateway's",
        "runner",
        "gateway_setup.py",
        "        worst_case_multiplier=max(plan.worst_case_multiplier, config.worst_case_multiplier),",
        "        worst_case_multiplier=plan.worst_case_multiplier,",
    ),
    M(
        "[I02] a failed anchor write is not remembered by the ledger",
        B,
        "ledger.py",
        "                self._note_anchor_failure(exc, head)\n            else:",
        "                pass\n            else:",
    ),
    M(
        "[I02] a known anchor lag is not repaired or refused before reserving",
        G,
        "admission.py",
        "        if self._ledger.anchor_fault is not None:\n            self._ledger.sync_anchor()",
        "        if False:\n            self._ledger.sync_anchor()",
    ),
    M(
        "[I02] a reservation whose anchor could not be written is forwarded",
        G,
        "admission.py",
        "        fault = self._ledger.anchor_fault\n        if fault is not None:\n            # The reservation is committed",
        "        fault = None\n        if fault is not None:\n            # The reservation is committed",
    ),
    M(
        "[I02] a reservation whose anchor could not be written is kept open",
        G,
        "admission.py",
        "            self.release_unbilled(ticket, reason=reason)\n        except SettlementFailed:",
        "            pass\n        except SettlementFailed:",
    ),
    M(
        "[I02] a gateway starts although it cannot write the anchor",
        G,
        "server.py",
        "            controller.anchor_for_start()  # a crash can leave the head anchor behind the ledger",
        "            pass",
    ),
    M(
        "[I02] the live status hides a failed anchor",
        G,
        "app.py",
        '            "ledger_anchor": self.controller.anchor_status(),',
        '            "ledger_anchor": {"ok": True},',
    ),
    M(
        "[I02] syncing creates an anchor that is missing",
        B,
        "ledger.py",
        "            if anchor is None:\n                raise LedgerCorruptError(self._missing_anchor(len(result.entries)))\n            if anchor != result.head:",
        "            if anchor != result.head:",
    ),
    M(
        "[I02] a repaired anchor keeps the fault",
        B,
        "ledger.py",
        "            self._anchor_fault = None\n            return result.head",
        "            return result.head",
    ),
    M(
        "[I04] the status takes its limits from the file",
        G,
        "status.py",
        "    shown = live_limits if live_limits is not None else file_limits",
        "    shown = file_limits",
    ),
    M(
        "[I04] a limit that differs from the running gateway's is not a reason",
        G,
        "status.py",
        "            for name, (seen, wanted) in limits_differences(live_limits, file_limits).items():",
        "            for name, (seen, wanted) in {}.items():",
    ),
    M(
        "[I04] the gateway records no limits",
        G,
        "server.py",
        '            "limits": self.config.enforced_limits(),',
        '            "limits": {},',
    ),
    M(
        "[I05] any service with no network counts for the task",
        "harbor",
        "routes.py",
        '    main = merged.get(_MAIN_SERVICE)\n    if main is None or main.get("network_mode") != _NO_NETWORK:',
        '    main = merged.get(_MAIN_SERVICE) or {}\n    if not any(d.get("network_mode") == _NO_NETWORK for d in merged.values()):',
    ),
    M(
        "[I05] a helper with a network of its own does not matter",
        "harbor",
        "routes.py",
        '        definition.get("network_mode") in (_NO_NETWORK, _SHARES_MAIN)',
        '        definition.get("network_mode") in (_NO_NETWORK, _SHARES_MAIN, None)',
    ),
    M(
        "[I05] an overlay that cannot be read is skipped",
        "harbor",
        "routes.py",
        "        services = _compose_services(path)\n        if services is None:\n            return False",
        "        services = _compose_services(path)\n        if services is None:\n            continue",
    ),
    M(
        "[I05] the first file wins instead of the later one",
        "harbor",
        "routes.py",
        "            merged.setdefault(name, {}).update(definition)",
        "            merged.setdefault(name, definition)",
    ),
    M(
        "[I06] the scrubber does not know base64",
        G,
        "credentials.py",
        "        *_base64_cores(raw),\n",
        "",
    ),
    M(
        "[I06] the base64 cores keep the characters that depend on the neighbours (front)",
        G,
        "credentials.py",
        "        core = block[_BASE64_LEADING_UNSTABLE[shift] : len(block) - trailing]",
        "        core = block[: len(block) - trailing]",
    ),
    M(
        "[I06] the base64 cores keep the character that depends on the next byte (end)",
        G,
        "credentials.py",
        "        trailing = 1 if (shift + len(raw)) % 3 else 0",
        "        trailing = 0",
    ),
    M(
        "[I06] the scrubber does not know the URL-safe base64 alphabet",
        G,
        "credentials.py",
        '        cores.add(core.replace("+", "-").replace("/", "_"))\n',
        "",
    ),
    M(
        "[I07] a halt during the token count is not noticed",
        G,
        "app.py",
        "            # the order to stop admitting, and nothing may be reserved or sent after it.\n            self._check_running()",
        "            # the order to stop admitting, and nothing may be reserved or sent after it.\n            pass",
    ),
    M(
        "[I07] a halt during the reservation is not noticed before forwarding",
        G,
        "app.py",
        '                self._check_running()\n            except Refusal as refusal:\n                self.state.count("released_unsent")',
        '                pass\n            except Refusal as refusal:\n                self.state.count("released_unsent")',
    ),
    M(
        "[I07] a request refused before forwarding keeps its reservation",
        G,
        "app.py",
        '        Marks the record as settled (nothing booked) so that nothing books it a second time.\n        """\n        try:\n            await asyncio.shield(\n                self._in_ledger(self.controller.release_unbilled, ticket, reason=reason)\n            )',
        '        Marks the record as settled (nothing booked) so that nothing books it a second time.\n        """\n        try:\n            await asyncio.sleep(0)',
    ),
    M(
        "[I08] a stream's final count may come from an earlier delta",
        G,
        "app.py",
        '        if "output_tokens" not in self.final_usage:',
        '        if "output_tokens" not in self.delta_usage:',
    ),
    M(
        "[I08] a cumulative output count that goes down is trusted",
        G,
        "app.py",
        "                if type(before) is int and type(after) is int and after < before:",
        "                if False:",
    ),
    # ---- the second independent review (docs/reviews/gateway_independent_review.md, R2-F1 to
    # R2-F4 and its observations).  First the six mutants of its own table that the suites let
    # survive; their killers are in tests/review/test_review_gateway_indep2_*.py.
    M(
        "[R2 m04] the byte bound counts characters, not bytes",
        G,
        "request.py",
        "            len(raw) + config.fallback_overhead_tokens + images * config.image_allowance_tokens",
        '            len(raw.decode("utf-8", "replace"))\n            + config.fallback_overhead_tokens\n            + images * config.image_allowance_tokens',
    ),
    M(
        "[R2 m10] a settlement is never retried",
        G,
        "admission.py",
        "_SETTLE_ATTEMPTS: Final = 4",
        "_SETTLE_ATTEMPTS: Final = 1",
    ),
    M(
        "[R2 m12] contention at exactly the ceiling is a final refusal",
        B,
        "ceiling.py",
        "        transient = transient and exact_add(total.spent, amount) <= limit",
        "        transient = transient and exact_add(total.spent, amount) < limit",
    ),
    M(
        "[R2 m17] the new anchor is renamed into place before it is durable",
        B,
        "ledger.py",
        "            _write_all(fd, payload)\n            os.fsync(fd)\n        finally:",
        "            _write_all(fd, payload)\n        finally:",
    ),
    M(
        "[R2 m18] the status shows the room under the ceiling without the open reservations",
        G,
        "status.py",
        "        available = exact_sub(exact_sub(ceiling, spent), reserved)",
        "        available = exact_sub(ceiling, spent)",
    ),
    M(
        "[R2 m21] a well-formed provider 5xx does not feed the breaker",
        G,
        "app.py",
        "        if status >= 500:\n            self._upstream_failed()\n        elif status != 429:",
        "        if False:\n            self._upstream_failed()\n        elif status != 429:",
    ),
    # R2-F1: an inline image is charged by its pixels, not its bytes
    M(
        "[R2-F1] an inline image adds nothing to the byte bound",
        G,
        "request.py",
        "            images += 1",
        "            images += 0",
    ),
    M(
        "[R2-F1] the allowance is not added to the byte bound",
        G,
        "request.py",
        "            len(raw) + config.fallback_overhead_tokens + images * config.image_allowance_tokens",
        "            len(raw) + config.fallback_overhead_tokens",
    ),
    M(
        "[R2-F1] images inside a tool result are not counted",
        G,
        "request.py",
        '            images += _check_blocks(block["content"], f"{where} tool_result", allowed, depth + 1)',
        '            _check_blocks(block["content"], f"{where} tool_result", allowed, depth + 1)',
    ),
    M(
        "[R2-F1] images inside a document are not counted",
        G,
        "request.py",
        '                images += _check_blocks(\n                    source.get("content")',
        '                _check_blocks(\n                    source.get("content")',
    ),
    M(
        "[R2-F1] the configuration accepts an allowance below the most one image costs",
        G,
        "config.py",
        "        if self.image_allowance_tokens < MIN_IMAGE_ALLOWANCE_TOKENS:",
        "        if False:",
    ),
    M(
        "[R2-F1] the allowance floor is the old 1,600-token figure",
        G,
        "bounds.py",
        "MIN_IMAGE_ALLOWANCE_TOKENS: Final = 4_784",
        "MIN_IMAGE_ALLOWANCE_TOKENS: Final = 1_568",
    ),
    # the observation on the API version: only the version LiteLLM sends is forwarded
    M(
        "[R2 version] any API version is forwarded",
        G,
        "request.py",
        "    if version not in config.allowed_anthropic_versions:",
        "    if False:",
    ),
    M(
        "[R2 version] a configuration may list no API version",
        G,
        "config.py",
        "        if not self.allowed_anthropic_versions or any(",
        "        if any(",
    ),
    M(
        "[R2 version] a listed version need not be a date",
        G,
        "config.py",
        "            _API_VERSION.fullmatch(version) is None for version in self.allowed_anthropic_versions",
        "            False for version in self.allowed_anthropic_versions",
    ),
    # R2-F4: a paid condition sends no temperature a model rejects
    M(
        "[R2-F4] a paid condition's temperature is not looked at",
        "harbor",
        "routes.py",
        "    if paid:\n        _check_paid_temperature(request.model, kwargs, what)",
        "    if paid:\n        pass",
    ),
    M(
        "[R2-F4] a model that removed sampling takes a number",
        "harbor",
        "routes.py",
        '    if treatment == "none":',
        "    if False:",
    ),
    M(
        "[R2-F4] Sonnet 5.5 and Haiku 5.5 take any number",
        "harbor",
        "routes.py",
        '    if treatment == "default" and number != DEFAULT_TEMPERATURE:',
        "    if False:",
    ),
    M(
        "[R2-F4] a model that is not in the table takes a number",
        "harbor",
        "routes.py",
        "    if treatment is None:",
        "    if False:",
    ),
    M(
        "[R2-F4] a temperature above the API's range is let through",
        "harbor",
        "routes.py",
        "    if number > PAID_TEMPERATURE_MAX:",
        "    if False:",
    ),
    M(
        "[R2-F4] a null temperature is read as a value",
        "harbor",
        "routes.py",
        "    if value is None:\n        return\n    number = _temperature_number(value)",
        "    if False:\n        return\n    number = _temperature_number(value)",
    ),
    M(
        "[R2-F4] the last look at the Harbor document skips the temperature",
        "harbor",
        "routes.py",
        '            _check_paid_temperature(entry.get("model_name"), kwargs, what)\n',
        "            pass\n",
    ),
    M(
        "[R2-F4] the word is sent to Harbor as if it were a temperature",
        "runner",
        "spec.py",
        "        if self.sampling.temperature != PROVIDER_DEFAULT:",
        "        if True:",
    ),
    # R2-F3: the agent options of a paid condition are an allow-list
    M(
        "[R2-F3] a paid condition may carry any agent option",
        "harbor",
        "routes.py",
        "    unknown = sorted(set(kwargs) - GATEWAY_AGENT_OPTIONS)",
        "    unknown = []",
    ),
    M(
        "[R2-F3] the route check does not look at the agent options of a paid condition",
        "harbor",
        "routes.py",
        "    _check_gateway_options(request.kwargs, what)",
        "    pass",
    ),
    M(
        "[R2-F3] the last look at the Harbor document skips the agent options",
        "harbor",
        "routes.py",
        "            _check_gateway_options(kwargs, what)\n",
        "            pass\n",
    ),
    M(
        "[R2-F3] extra_env is on the allow-list",
        "harbor",
        "routes.py",
        '        "parser_name",\n',
        '        "parser_name",\n        "extra_env",\n',
    ),
]


def package_dir(copy: Path, package: str) -> Path:
    return copy / "src" / "cascadebench" / package


def prepare_copy(worker: int) -> Path:
    copy = WORK / f"tree-{worker}"
    shutil.rmtree(copy, ignore_errors=True)
    copy.mkdir(parents=True)
    shutil.copytree(ROOT / "src" / "cascadebench", copy / "src" / "cascadebench")
    shutil.copytree(ROOT / "configs", copy / "configs")
    return copy


def run_suites(copy: Path, tmp: Path) -> tuple[bool, str]:
    """Run the suites on ``copy``; return (all passed, the first failing test or error)."""
    for cache in copy.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    env = {
        **os.environ,
        "PYTHONPATH": str(copy / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp),
    }
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-x",
            "-n",
            str(XDIST_WORKERS),
            "-m",
            "not docker",
            "-p",
            "no:cacheprovider",
            # compares a path of the repository with the path of the (copied) module
            "--deselect",
            "tests/budget/test_budget_pricing.py::test_default_pricing_path_is_the_repository_file",
            *SUITES,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    first = next(
        (
            line.strip()
            for line in done.stdout.splitlines()
            if line.startswith(("FAILED tests", "ERROR tests"))
        ),
        "",
    )
    return done.returncode == 0, first


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only", help="run only the mutations whose name contains this text (a|b: either)"
    )
    parser.add_argument("--jobs", type=int, default=1, help="mutations to run at the same time")
    args = parser.parse_args()
    wanted = args.only.split("|") if args.only else []
    chosen = [m for m in MUTATIONS if not wanted or any(part in m.name for part in wanted)]
    workers = max(1, min(args.jobs, len(chosen)))
    trees = [prepare_copy(i) for i in range(workers)]
    temps = [WORK / f"tmp-{i}" for i in range(workers)]
    for temp in temps:
        temp.mkdir(parents=True, exist_ok=True)
    print(f"baseline of the unmutated copies ({workers} at a time) ...", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        baselines = list(pool.map(lambda i: run_suites(trees[i], temps[i]), range(workers)))
    for ok, failing in baselines:
        if not ok:
            print(f"the baseline fails: fix the suites first ({failing})")
            return 99
    started = time.monotonic()
    lock = threading.Lock()
    queue: list[tuple[int, Mutation]] = list(enumerate(chosen))
    results: dict[int, tuple[str, Mutation, str]] = {}

    def work(worker: int) -> None:
        while True:
            with lock:
                if not queue:
                    return
                index, mutation = queue.pop(0)
            path = package_dir(trees[worker], mutation.package) / mutation.file
            original = path.read_text()
            if original.count(mutation.old) != 1:
                outcome, failing = (
                    "SKIPPED",
                    f"code to mutate found {original.count(mutation.old)}x",
                )
            else:
                try:
                    path.write_text(original.replace(mutation.old, mutation.new, 1))
                    passed, failing = run_suites(trees[worker], temps[worker])
                finally:
                    path.write_text(original)
                outcome = "SURVIVED" if passed else "killed"
            with lock:
                results[index] = (outcome, mutation, failing)
                note = (
                    "  (equivalent mutant)" if outcome == "SURVIVED" and mutation.equivalent else ""
                )
                by = f"   <- {failing[:150]}" if failing else ""
                print(f"{outcome:<8}  {mutation.name}{note}{by}", flush=True)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    survivors = sum(
        1
        for outcome, mutation, _ in results.values()
        if outcome in ("SURVIVED", "SKIPPED")
        and not (outcome == "SURVIVED" and mutation.equivalent)
    )
    killed = sum(1 for outcome, _, _ in results.values() if outcome == "killed")
    print(
        f"done in {time.monotonic() - started:.0f} s: {killed} killed, "
        f"{len(results) - killed} not killed, unexplained survivors: {survivors}"
    )
    return survivors


if __name__ == "__main__":
    raise SystemExit(main())

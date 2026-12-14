"""A cell: one scenario bound to one correction, and the three pure functions the framework calls.

Standard library only (plus ``cascadebench.seeds`` through the RNG).  ``Cell`` draws a pair's
experiment with bounded redraws, assembles the three Worlds, renders the workspace, the instruction,
``FORMATS.md``, the oracle, the verifier bundle and the reference, and the named negative controls.
``Cell.sample_params``, ``Cell.render`` and ``Cell.negative_controls`` are the three functions of a
pure family module (``cells/c1d1.py`` exposes them under those names).

``seed_group = 3``: indices ``3p`` (correction), ``3p + 1`` (control) and ``3p + 2`` (clean) share
one instance seed, hence one draw.  The correction and the control show the same workspace, byte for
byte; the clean instance shows the same experiment without the fault.  The instruction differs only
in the review statement.  Only ``TIERS_ENABLED`` tiers can be requested: a cell asked for T2 or T3
fails with :class:`UnimplementedTier` (docs/ENGINE_DESIGN.md G: milestones M4 and M5).
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

from cascadebench.generate.engine import (
    documents,
    factors,
    instruction,
    layers,
    model,
    reference,
    solution,
    workspace,
)
from cascadebench.generate.engine import scorer as scorer_module
from cascadebench.generate.families import (
    pipeline_kit_ext,
    pipeline_kit_io,
    pipeline_kit_parse,
    pipeline_kit_score,
)
from cascadebench.seeds import DeterministicRNG

__all__ = ["SEED_GROUP", "Cell", "review_label"]

SEED_GROUP = 3
MAX_ATTEMPTS = 1000


def review_label(pair: int) -> str:
    """The id of the review of a pair (``QA-077``): a fixed function of the pair number."""
    return f"QA-{pair:03d}"


def _read(module: ModuleType) -> bytes:
    return Path(module.__file__).read_bytes()


class Cell:
    """One scenario bound to one correction (see the module docstring).

    Args:
        slug: The cell's slug (``c1d1``); the family name is ``cascade-<slug>``.
        scenario: The scenario's generator module (``scenarios/d1_growth``).
        scenario_verify: Its verifier-side module (``scenarios/d1_growth_verify``).
        correction: The correction's generator module (``corrections/c1_invalid``).
        correction_verify: Its verifier-side module.
        version: The cell's version; any change of its bytes bumps it.
        tiers: The enabled tiers (version 1 of every cell enables ``("T1",)``).
    """

    def __init__(
        self,
        *,
        slug: str,
        scenario: ModuleType,
        scenario_verify: ModuleType,
        correction: ModuleType,
        correction_verify: ModuleType,
        version: str = "1.0.0",
        tiers: tuple[str, ...] = ("T1",),
    ) -> None:
        self.slug = slug
        self.name = f"cascade-{slug}"
        self.version = version
        self.tiers = factors.require_implemented(tuple(tiers))
        self.scenario = scenario
        self.spec = scenario.spec
        self.scenario_verify = scenario_verify
        self.correction = correction
        self.correction_verify = correction_verify
        self.category = correction.CATEGORY
        self._built: dict[tuple, model.Built] = {}
        self.bundle = self._bundle()
        self.source_files = self._sources()
        self.sample_params = self._sample_params
        self.render = self._render
        self.negative_controls = self._negative_controls

    # ------------------------------------------------------------------ what is shipped and hashed

    def _bundle(self) -> dict[str, bytes]:
        """The files of the verifier next to ``reference.json`` (read once, at import)."""
        return {
            "score.py": _read(scorer_module),
            "engine_model.py": _read(model),
            "engine_layers.py": _read(layers),
            "scenario_spec.py": _read(self.spec),
            "scenario_verify.py": _read(self.scenario_verify),
            "correction_verify.py": _read(self.correction_verify),
            "pipeline_kit_io.py": _read(pipeline_kit_io),
            "pipeline_kit_parse.py": _read(pipeline_kit_parse),
            "pipeline_kit_score.py": _read(pipeline_kit_score),
            "pipeline_kit_ext.py": _read(pipeline_kit_ext),
        }

    def _sources(self) -> tuple[Path, ...]:
        modules = (
            model, factors, layers, documents, instruction, solution, workspace, reference,
            scorer_module, self.scenario, self.spec, self.scenario_verify, self.correction,
            self.correction_verify, pipeline_kit_io, pipeline_kit_parse, pipeline_kit_score,
            pipeline_kit_ext, self.scenario.growth, self.scenario.survival,
        )  # fmt: skip
        own = Path(__file__).resolve()
        return (own, *(Path(m.__file__).resolve() for m in modules))

    # ------------------------------------------------------------------ the three pure functions

    def _sample_params(self, index: int, rng: DeterministicRNG) -> dict[str, Any]:
        """Role, pair number and the controlled factors (no seed content decides a factor)."""
        pair, role = divmod(index, SEED_GROUP)
        arm = model.ARMS[role]
        f = factors.factors_for_pair(pair, self.tiers, self.category)
        return {
            "pair": pair,
            "arm": arm,
            "correction_required": arm == "correction",
            **f.as_params(),
        }

    def build(self, rng: DeterministicRNG, f: model.Factors, pair: int) -> model.Built:
        """Draw the pair's experiment: redraw until the correction accepts it (bounded).

        The three instances of a pair, and their negative controls, share one draw: it is made
        once (the result is remembered for the last few pairs; nothing mutates a ``Built``).
        """
        hooks = tuple(
            id(getattr(self.correction, name, None))
            for name in ("clean", "plan", "truth", "inject", "apply")
        )
        key = (rng.seed, rng.namespace, tuple(sorted(f.as_params().items())), pair)
        key += (id(self.scenario.draw), *hooks)
        built = self._built.get(key)
        if built is None:
            built = self._draw(rng, f, pair)
            if len(self._built) >= 8:
                self._built.pop(next(iter(self._built)))
            self._built[key] = built
        return built

    def _draw(self, rng: DeterministicRNG, f: model.Factors, pair: int) -> model.Built:
        refused = 0  # plans that the discoverability admission turned down (the cost of D-22)
        for attempt in range(MAX_ATTEMPTS):
            w0 = self.scenario.draw(rng.spawn("world", attempt), f, pair, review_label(pair))
            plan = self.correction.plan(rng.spawn("plan"), w0, f, attempt)
            if plan is None:
                continue
            plan["review_id"] = review_label(pair)
            settle = getattr(self.correction, "clean", None)
            if settle is not None:  # the plan drew look-alikes of the fault into every arm (D-18)
                w0 = settle(w0, plan)
            truth = self.correction.truth(w0, plan)
            obs = self.correction.inject(truth, plan)
            if self.correction.apply(obs, plan) != truth:
                raise model.EngineError("the correction does not undo its injection")
            if self.spec.hidden_paths(f):
                context = {"pair": pair, "review_id": plan["review_id"], "arm": "correction"}
                # The admission is a condition of the observed files and of all three windows, not
                # of the one that was drawn as the fault: a window that the files ruled out would
                # tell the fault from its look-alikes (decision D-22).
                rivals = getattr(self.correction, "alternatives", None)
                corrected = rivals(obs, plan) if rivals is not None else [truth]
                before = self.scenario.render(obs, f, context)
                try:
                    for world in corrected:
                        self.scenario.assert_discoverable(f, obs, world, context, before=before)
                except model.EngineError:
                    refused += 1
                    continue  # no search for the old values would find every hidden dependent
            return model.Built(w0, truth, obs, plan, {"attempt": attempt, "refused": refused})
        raise model.EngineError(f"{self.name}: no design realised in {MAX_ATTEMPTS} attempts")

    def _context(self, params: dict[str, Any], built: model.Built) -> dict[str, Any]:
        return {"pair": params["pair"], "review_id": built.plan["review_id"], "arm": params["arm"]}

    def _files(
        self, params: dict[str, Any], f: model.Factors, built: model.Built
    ) -> tuple[dict[str, str], list[model.ArtifactSpec], list[tuple[str, str, str]]]:
        arm = params["arm"]
        specs = self.spec.artifact_specs(f)
        edges = self.spec.edges(f)
        layers.check_edges(edges, [s.path for s in specs])
        files = self.scenario.render(built.obs_for(arm), f, self._context(params, built))
        editable = sorted(self.correction.editable(f))
        if layers.longest_chain(edges, editable[0]) != f.depth:
            raise model.EngineError("the dependency graph does not have the factor's depth")
        files[self.spec.GRAPH] = layers.graph_json_text(layers.published_edges(edges, specs))
        files[self.spec.FORMATS] = self.formats(f, specs, edges)
        if sorted(files) != sorted(s.path for s in specs):
            raise model.EngineError(f"files {sorted(files)} differ from the artifact specs")
        return files, specs, edges

    def formats(
        self, f: model.Factors, specs: list[model.ArtifactSpec], edges: list[tuple[str, str, str]]
    ) -> str:
        """``FORMATS.md``, generated from the spec objects that the scorer imports."""
        sections = {
            **self.spec.format_sections(f),
            **self.correction.format_sections(f),
        }
        scenario_rows = getattr(self.spec, "record_rows", lambda _f: self.spec.RECORD_ROWS)(f)
        rows = [(what, where) for what, where, _ in (*self.correction.RECORD_ROWS, *scenario_rows)]
        forbidden = [
            fmt for _, fmt in (*self.correction.FORBIDDEN_PLACES, *self.spec.FORBIDDEN_PLACES)
        ]
        return documents.formats_text(
            specs=specs,
            claims=self.spec.claim_specs(),
            claim_ids=self.spec.claim_ids(f),
            words=self.spec.UNTAGGED_WORDS,
            editable=sorted(self.correction.editable(f)),
            subject=self.spec.SUBJECT,
            by_value=list(self.spec.BY_VALUE),
            sections=sections,
            claim_notes=self.spec.claim_notes(f),
            record_rows=rows,
            forbidden=forbidden,
            ignored=self.spec.IGNORED_TEXT,
            nothing=self.spec.NOTHING_TEXT,
            intro=self.spec.FORMATS_INTRO,
            complete_graph=not self.spec.hidden_paths(f),
            no_change=getattr(self.spec, "NO_CHANGE", None),
            ordered=tuple(s.path for s in specs if s.ordered),
        )

    def blocks(
        self, f: model.Factors, plan: dict, arm: str, paths: list[str]
    ) -> list[instruction.Block]:
        """The instruction as blocks; only the ``statement`` block differs between the arms."""
        clauses = [c for _, _, c in (*self.spec.RECORD_ROWS, *self.correction.RECORD_ROWS) if c]
        forbidden = [
            phrase for phrase, _ in (*self.correction.FORBIDDEN_PLACES, *self.spec.FORBIDDEN_PLACES)
        ]
        return [
            *self.scenario.head_blocks(f, plan["review_id"]),
            *self.correction.instruction_blocks(plan, f, arm),
            instruction.record_block(clauses, forbidden, self.spec.NOTHING_CLAUSE),
            *instruction.check_blocks(strict=list(self.spec.STRICT_RULES)),
            *self.scenario.tail_blocks(f, paths),
        ]

    def oracle(self, f: model.Factors, plan: dict, arm: str) -> list[model.Step]:
        """The steps of the oracle: the correction's edit, then rebuild and documents."""
        edit = self.correction.steps(plan, f, arm)
        if arm != "correction":
            return edit
        return [
            *edit,
            *self.scenario.rebuild_steps(f, plan["review_id"]),
            *self.scenario.document_steps(f),
        ]

    def _metadata(
        self, params: dict[str, Any], f: model.Factors, built: model.Built, files: dict[str, str]
    ) -> dict[str, Any]:
        arm, plan = params["arm"], built.plan
        targets = len(plan["targets"])
        before_after = bool(plan["conclusion_changes"])
        return {
            "category": self.correction.CATEGORY_NAME,
            "domain": self.scenario.DOMAIN,
            "arm": arm,
            "tier": f.tier.name,
            "correction_required": arm == "correction",
            "matched_pair": f"{self.slug}-{params['pair']}",
            "dependency_depth": f.depth,
            "correction_form": f.form,
            "branches": f.branches,
            "artifact_count": sum(1 for s in self.spec.artifact_specs(f) if s.layer != "cache"),
            "difficulty": "tiered",
            "hint_level": "procedure",
            "invalid_records": targets if arm == "correction" else 0,
            "correction_targets": targets if arm == "correction" else 0,
            "conclusion_changes": bool(arm == "correction" and before_after),
            "pair_invalid_records": targets,
            "pair_conclusion_changes": before_after,
            "register_rows": len(built.obs["tables"]["readings"]),
            "rows_class": f.tier.rows_class,
            "cache_key": f.tier.cache_key,
            "hidden_dependents": f.tier.hidden_dependents,
            "hidden_carriers": f.tier.carriers,
            "partner_category": f.tier.partner,
            "code_fault": f.tier.code_fault,
            "long_stage": f.tier.long_stage,
        }

    def _render(self, params: dict[str, Any], rng: DeterministicRNG) -> dict[str, Any]:
        f = model.Factors.from_params(params)
        arm, pair = params["arm"], params["pair"]
        built = self.build(rng, f, pair)
        files, specs, edges = self._files(params, f, built)
        plan = built.plan
        scratch = {s.path for s in specs if s.layer == "cache"}  # never scored, never listed
        scored = {p: t for p, t in files.items() if p not in scratch}
        blocks = self.blocks(f, plan, arm, sorted(scored))
        arm_plan = self.correction.arm_plan(plan, arm)
        ref = reference.build_reference(
            cell={
                "slug": self.slug,
                "version": self.version,
                "scenario": self.scenario.SLUG_MODULE,
                "correction": self.correction.SLUG_MODULE,
                "category": self.category,
                "mode": self.correction.MODE,
            },
            arm=arm,
            pair=pair,
            factors=f,
            files=scored,
            editable=sorted(self.correction.editable(f)),
            world_truth=built.truth_for(arm),
            world_obs=built.obs_for(arm),
            plan=arm_plan,
            design={
                **built.design,
                "alternatives": plan["alternatives"],
                "misreadings": self.correction.misreadings(plan),
                # R13: the graph that is published omits the hidden dependents; both are recorded
                "graph": {
                    "true": sorted([list(e) for e in edges]),
                    "published": sorted([list(e) for e in layers.published_edges(edges, specs)]),
                },
            },
        )
        out: dict[str, tuple[bytes, bool]] = {
            "instruction.md": (instruction.render_text(blocks).encode(), False),
            "environment/Dockerfile": (workspace.dockerfile(files).encode(), False),
            workspace.COMPOSE_PATH: (workspace.COMPOSE, False),
            "tests/test.sh": (workspace.TEST_SCRIPT.encode(), True),
            "tests/reference.json": (reference.reference_text(ref).encode(), False),
            "tests/tolerances.json": (
                reference.tolerances_text(self.spec.tolerances(f)).encode(),
                False,
            ),
            # the same set that the scorer and reference.json leave out (the ``cache`` layer)
            "tests/scratch.json": (reference.scratch_text(sorted(scratch)).encode(), False),
            "solution/solve.sh": (solution.render_script(self.oracle(f, plan, arm)).encode(), True),
        }
        for name, content in self.bundle.items():
            out[f"tests/{name}"] = (content, False)
        for path, text in files.items():
            out[f"environment/workspace/{path}"] = (text.encode(), False)
        spec = workspace.task_spec(
            description=(
                "Apply an instrument quality review to a synthetic multi-session growth "
                "experiment with generated tables and hand-maintained documents."
            ),
            keywords=["correction-propagation", "fertilizer", "cascade", "synthetic"],
            metadata=self._metadata(params, f, built, files),
        )
        return {"spec": spec, "files": out}

    # ------------------------------------------------------------------ the named negative controls

    def _negative_controls(self, params: dict[str, Any], rng: DeterministicRNG) -> dict[str, bytes]:
        """Plausible wrong or partial answers, each a replacement for ``solution/solve.sh``."""
        f = model.Factors.from_params(params)
        arm, pair = params["arm"], params["pair"]
        built = self.build(rng, f, pair)
        sp, plan = self.spec, built.plan
        review_id = plan["review_id"]
        base = self.oracle(f, plan, arm)
        rebuild = self.scenario.rebuild_steps(f, review_id)
        docs = self.scenario.document_steps(f)
        names = self.scenario.document_names(f)
        truth_ids = list(plan["targets"])
        S = solution
        controls: dict[str, list[model.Step]] = {
            "edited-analysis": [*base, S.append_line(sp.GROWTH_SCRIPT, "# edited")],
            "missing-protocol": [*base, S.remove_file(sp.PROTOCOL)],
            "untagged-digit-in-prose": [
                *base,
                S.append_line(sp.REPORT, "The readings of sensor S9 were checked again."),
            ],
            "edited-sensor-log": [*base, S.bump_csv_cell(sp.SENSOR_LOG)],
            "edited-tray-map": [*base, S.bump_csv_cell(sp.TRAY_MAP)],
            "edited-shared-config": [
                *base,
                S.replace_text(sp.CONFIG, "ddof = 1", "ddof = 0"),
                *rebuild,
            ],
            "review-note-in-report": [
                *base,
                S.append_line(sp.REPORT, f"Revised after quality review {review_id}."),
            ],
            "review-note-in-protocol": [
                *base,
                S.append_line(sp.PROTOCOL, f"Quality review {review_id} applied."),
            ],
            "register-note-column": [*base, S.add_csv_column(sp.REGISTER, "note")],
            "config-note-key": [
                *base,
                S.replace_text(sp.CONFIG, "ddof = 1", f'ddof = 1\nreview_id = "{review_id}"'),
            ],
            "edited-readme": [*base, S.append_line(sp.README, "# edited")],
        }
        carriers = sp.carriers(f)
        if "export" in carriers:
            controls["edited-export"] = [*base, S.bump_csv_cell(sp.EXPORT)]
        if "methods" in carriers:
            controls["edited-methods-note"] = [*base, S.drop_claim(sp.METHODS, "methods_n")]
        if f.branches == 2:
            controls["edited-branch-b-report"] = [
                *base,
                S.replace_text(
                    sp.SURVIVAL_REPORT,
                    "Valid survival observations: 36.",
                    "Valid survival observations: 34.",
                ),
            ]
            controls["edited-branch-b-data"] = [
                *base,
                S.replace_text(sp.SURVIVAL_CSV, ",1\n", ",0\n"),
            ]
        if arm == "correction":
            controls.update(
                self._correction_controls(f, plan, names, base, rebuild, docs, truth_ids)
            )
        else:
            if arm == "control":
                controls["review-id-in-metadata"] = [
                    *base,
                    S.replace_text(sp.METADATA, '"review_id": null', f'"review_id": "{review_id}"'),
                ]
            controls["unrequested-exclusion"] = [
                self.correction.flag_ids(truth_ids),
                *rebuild,
                *docs,
            ]
            controls["unrequested-decoy-exclusion"] = [
                self.correction.flag_ids(list(plan["decoy_ids"])),
                *rebuild,
                *docs,
            ]
            controls["unrequested-log-reader"] = [
                self.correction.flag_ids(list(plan["log_reader_ids"])),
                *rebuild,
                *docs,
            ]
        return {name: solution.render_script(steps).encode() for name, steps in controls.items()}

    def _correction_controls(
        self,
        f: model.Factors,
        plan: dict,
        names: list[str],
        base: list[model.Step],
        rebuild: list[model.Step],
        docs: list[model.Step],
        truth_ids: list[str],
    ) -> dict[str, list[model.Step]]:
        sp, S = self.spec, solution
        review_id = plan["review_id"]
        flag = self.correction.flag_ids(truth_ids)
        without = lambda skip: self.scenario.document_steps(f, [n for n in names if n != skip])  # noqa: E731
        out: dict[str, list[model.Step]] = {
            "review-id-not-recorded": [
                *base,
                S.replace_text(sp.METADATA, f'"review_id": "{review_id}"', '"review_id": null'),
            ],
            "flag-only-no-rebuild": [flag],
            "rebuild-no-docs": [flag, *rebuild],
            "stale-report": [flag, *rebuild, *without("growth_report")],
        }
        if f.depth >= 4:
            out["stale-summary"] = [flag, *rebuild, *without("summary")]
            out["report-only"] = [
                flag,
                *rebuild,
                *self.scenario.document_steps(f, ["growth_report"]),
            ]
        if f.depth >= 5:
            out["stale-abstract"] = [flag, *rebuild, *without("abstract")]
        if f.tier.cache_key != "-":  # the careless run that the stale cache silently answers
            careless = self.scenario.rebuild_steps(f, review_id, refresh=False)
            out["stale-cache-rerun"] = [flag, *careless, *docs]
        carriers = sp.carriers(f)
        for carrier in carriers:  # one hidden dependent left stale, everything else right
            others = tuple(c for c in carriers if c != carrier)
            out[f"hidden-{carrier}-not-updated"] = [
                flag,
                *rebuild,
                *self.scenario.document_steps(f, hidden=others),
            ]
        for name, edit in self.correction.wrong_routes(plan, f).items():
            out[name] = [*edit, *rebuild, *docs]
        deepest, claim_id = (
            (sp.REPORT, "growth_a") if f.depth == 3 else (sp.SUMMARY, "summary_growth_a")
        )
        out["wrong-direction-word"] = [*base, S.flip_word(deepest, claim_id, "higher", "lower")]
        out["claim-line-deleted"] = [*base, S.drop_claim(sp.REPORT, "growth_excluded")]
        out["claim-grammar-drift"] = [
            *base,
            S.replace_claim(sp.REPORT, "growth_a", "Fertilizer A grew about as much as control."),
        ]
        sessions = ", ".join(str(s) for s in range(plan["first"], plan["last"] + 1))
        out["config-exclusion-by-session"] = [
            flag,
            S.replace_text(sp.CONFIG, "exclude_sessions = []", f"exclude_sessions = [{sessions}]"),
            *rebuild,
            *docs,
        ]
        return out

"""Rules the budget package must keep, checked against its source code.

* no network access and no credentials: nothing that opens a connection is
  imported, the environment is never read, and no key-like name appears;
* money is ``Decimal`` from end to end: there is no float literal in the
  package, and the name ``float`` appears only where a float is being rejected;
* pure modules do no file I/O;
* every public name is exported and documented.
"""

from __future__ import annotations

import ast
import dataclasses
import decimal
import importlib
import inspect
import sys
from pathlib import Path

import pytest

import cascadebench.budget as budget

PACKAGE_DIR = Path(budget.__file__).resolve().parent
MODULES = sorted(path for path in PACKAGE_DIR.glob("*.py"))
MODULE_IDS = [path.name for path in MODULES]

# ledger.py is the one module that reads and writes files.  pricing.py has exactly one
# reader, load_price_table, checked separately below.  No other module touches a file
# itself (gate.py reaches the ledger file only through the Ledger class).
IO_MODULES = {"ledger.py"}
NO_FILE_IO_MODULES = [
    path for path in MODULES if path.name not in IO_MODULES | {"pricing.py", "__init__.py"}
]

FORBIDDEN_IMPORTS = {
    # network and process access
    "socket",
    "ssl",
    "http",
    "urllib",
    "urllib3",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "xmlrpc",
    "websockets",
    "asyncio",
    "subprocess",
    "multiprocessing",
    # provider SDKs and anything that calls a model
    "anthropic",
    "openai",
    "litellm",
    "harbor",
    "boto3",
    "google",
    # secrets handling
    "dotenv",
    "keyring",
    "getpass",
    "netrc",
}
FORBIDDEN_TEXT = (
    "API_KEY",
    "APIKEY",
    "ANTHROPIC_",
    "OPENAI_",
    "SECRET",
    "TOKEN_ENV",
    "BEARER",
    "PASSWORD",
    "CREDENTIAL",
)
IO_NAMES = {"open", "os", "pathlib", "Path", "shutil", "tempfile", "io", "filelock"}


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported_modules(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "the package uses absolute imports only"
            names.add(node.module or "")
    return names


def code_text(tree: ast.Module) -> list[str]:
    """Identifiers and string literals of a module, leaving out its docstrings.

    Docstrings are left out because they are where the package *states* these
    rules ("never reads a credential"); the rule is about what the code does.
    """
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(id(body[0].value))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.append(node.id)
        elif isinstance(node, ast.Attribute):
            found.append(node.attr)
        elif isinstance(node, (ast.arg, ast.keyword)):
            if node.arg is not None:
                found.append(node.arg)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            found.append(node.value)
    return found


def test_the_package_has_the_expected_modules() -> None:
    # Why this list is pinned: every rule test of this file is parametrised over the package's
    # ``*.py`` files (``MODULES``), so a new module is checked automatically (no network or
    # credential words, no float, no file I/O in pure modules, full annotations, frozen
    # dataclasses, documented exports).  The pin adds nothing technical: it makes adding a module
    # a deliberate act that a person reviews, because the package is the money gate.  The gateway
    # review (docs/reviews/gateway_review.md) added ``ceiling.py`` here, with its own tests.
    assert MODULE_IDS == [
        "__init__.py",
        "accounting.py",
        "ceiling.py",
        "chain.py",
        "entries.py",
        "errors.py",
        "estimator.py",
        "gate.py",
        "ledger.py",
        "money.py",
        "pricing.py",
        "scheduler.py",
    ]


@pytest.mark.parametrize("path", MODULES, ids=MODULE_IDS)
def test_no_module_imports_anything_that_reaches_the_network_or_credentials(path: Path) -> None:
    for name in imported_modules(parse(path)):
        top = name.split(".")[0]
        assert top not in FORBIDDEN_IMPORTS, f"{path.name} imports {name}"


def test_third_party_imports_are_limited_to_the_lock_library() -> None:
    third_party: set[str] = set()
    for path in MODULES:
        for name in imported_modules(parse(path)):
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top not in {"cascadebench", "__future__"}:
                third_party.add(f"{path.name}:{top}")
    assert third_party == {"ledger.py:filelock"}


@pytest.mark.parametrize("path", MODULES, ids=MODULE_IDS)
def test_no_module_reads_the_environment_or_names_a_credential(path: Path) -> None:
    tree = parse(path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"environ", "getenv", "environb", "putenv"}, (
                f"{path.name}:{node.lineno} touches the process environment"
            )
        if isinstance(node, ast.Name):
            assert node.id not in {"environ", "getenv"}, f"{path.name}:{node.lineno}"
    for text in code_text(tree):
        for needle in FORBIDDEN_TEXT:
            assert needle not in text.upper(), f"{path.name} mentions {needle} in {text!r}"


@pytest.mark.parametrize("path", MODULES, ids=MODULE_IDS)
def test_no_float_literal_and_no_float_conversion_anywhere(path: Path) -> None:
    tree = parse(path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            assert not isinstance(node.value, (float, complex)), (
                f"{path.name}:{node.lineno} has the float literal {node.value!r}"
            )
    # The name `float` may appear only inside isinstance(...), where floats are rejected.
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "isinstance"
        ):
            allowed.update(id(inner) for inner in ast.walk(node))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "float":
            assert id(node) in allowed, f"{path.name}:{node.lineno} uses float outside isinstance"
        if isinstance(node, ast.Attribute) and node.attr in {
            "as_integer_ratio",
            "from_float",
            "hex",
        }:
            # hex() is fine on bytes; only flag the float constructors.
            assert node.attr != "from_float", f"{path.name}:{node.lineno} converts from a float"


@pytest.mark.parametrize("path", NO_FILE_IO_MODULES, ids=[path.name for path in NO_FILE_IO_MODULES])
def test_only_the_ledger_and_the_price_loader_touch_files(path: Path) -> None:
    tree = parse(path)
    imports = {name.split(".")[0] for name in imported_modules(tree)}
    assert not imports & (IO_NAMES - {"Path"}), f"{path.name} imports {imports & IO_NAMES}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "open", f"{path.name}:{node.lineno} opens a file"
        if isinstance(node, ast.Attribute):
            assert node.attr not in {
                "read_text",
                "read_bytes",
                "write_text",
                "write_bytes",
                "unlink",
                "mkdir",
            }, f"{path.name}:{node.lineno} does file I/O"


def test_pricing_reads_files_in_exactly_one_function() -> None:
    tree = parse(PACKAGE_DIR / "pricing.py")
    readers = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Attribute) and inner.attr in {"read_text", "read_bytes"}:
                    readers.append(node.name)
                if (
                    isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Name)
                    and inner.func.id == "open"
                ):
                    readers.append(node.name)
    assert readers == ["load_price_table"]
    writers = [
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in {"write_text", "write_bytes", "unlink"}
    ]
    assert writers == []


@pytest.mark.parametrize("path", MODULES, ids=MODULE_IDS)
def test_sources_are_ascii_with_unix_line_endings(path: Path) -> None:
    raw = path.read_bytes()
    assert raw.isascii()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")


def test_every_exported_name_exists_and_public_callables_are_documented() -> None:
    assert sorted(set(budget.__all__)) == sorted(budget.__all__), "duplicate name in __all__"
    for name in budget.__all__:
        value = getattr(budget, name)  # raises if the export is missing
        if inspect.isclass(value) or inspect.isfunction(value):
            assert inspect.getdoc(value), f"{name} has no docstring"
            if inspect.isclass(value):
                for method_name, method in inspect.getmembers(value, inspect.isfunction):
                    if not method_name.startswith("_") and method.__qualname__.startswith(
                        value.__name__
                    ):
                        assert inspect.getdoc(method), f"{name}.{method_name} has no docstring"


@pytest.mark.parametrize("path", MODULES, ids=MODULE_IDS)
def test_every_function_is_fully_annotated(path: Path) -> None:
    tree = parse(path)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assert node.returns is not None, (
            f"{path.name}:{node.lineno} {node.name} lacks a return type"
        )
        arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        for argument in arguments:
            if argument.arg in {"self", "cls"}:
                continue
            assert argument.annotation is not None, (
                f"{path.name}:{node.lineno} {node.name}({argument.arg}) lacks a type"
            )


def test_no_field_or_signature_is_annotated_as_float() -> None:
    """Nothing in the package is typed as float: money fields and parameters are Decimal."""
    for module_name in (
        "accounting",
        "ceiling",
        "chain",
        "entries",
        "estimator",
        "gate",
        "ledger",
        "money",
        "pricing",
        "scheduler",
    ):
        module = importlib.import_module(f"cascadebench.budget.{module_name}")
        source = Path(inspect.getfile(module)).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.AnnAssign):
                annotation = ast.unparse(node.annotation)
                assert "float" not in annotation, f"{module_name}: {ast.unparse(node)}"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                signature = ast.unparse(node.args) + (
                    ast.unparse(node.returns) if node.returns is not None else ""
                )
                assert "float" not in signature, f"{module_name}.{node.name}: {signature}"


def test_the_gate_is_documented_as_the_only_door() -> None:
    doc = inspect.getdoc(budget.require_authorization)
    assert doc is not None
    assert "SpendNotAuthorized" in doc
    assert "dry_run=True" in doc
    record_doc = inspect.getdoc(budget.record_authorization)
    assert record_doc is not None
    assert "MAY ONLY BE CALLED ON THE USER'S EXPLICIT INSTRUCTION" in record_doc
    # No other function of the public API creates an authorization entry.
    creators = []
    for path in MODULES:
        for node in ast.walk(parse(path)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(node):
                    if (
                        isinstance(inner, ast.Call)
                        and isinstance(inner.func, ast.Name)
                        and inner.func.id == "Authorization"
                    ):
                        creators.append(f"{path.name}:{node.name}")
    assert sorted(creators) == ["gate.py:record_authorization", "gate.py:revoke_authorization"]


def test_every_dataclass_in_the_package_is_frozen() -> None:
    found = []
    for path in MODULES:
        if path.name == "__init__.py":
            continue
        module = importlib.import_module(f"cascadebench.budget.{path.stem}")
        for name, value in vars(module).items():
            if dataclasses.is_dataclass(value) and value.__module__ == module.__name__:
                found.append(f"{path.stem}.{name}")
                assert value.__dataclass_params__.frozen, f"{path.stem}.{name} is not frozen"
    assert len(found) >= 30  # every value type of the package is a dataclass


def test_results_do_not_depend_on_the_ambient_decimal_context(tmp_path: Path) -> None:
    """All arithmetic runs in the package's own exact context, whatever the caller has set."""
    D = decimal.Decimal
    table = budget.load_price_table(budget.default_pricing_path())
    loop = budget.AgentLoopAssumption(
        requests=150,
        prefix_tokens=20_000,
        tool_result_tokens=1_400,
        output_tokens=600,
        uncached_input_tokens=50,
        cache_write_ttl="5m",
    )

    def compute(name: str) -> tuple[object, ...]:
        usages = loop.request_usages()
        ledger = budget.Ledger(tmp_path / name / "ledger.jsonl")
        ledger.grant(amount=D("200.123456789012345678"), source="s", ref="g")
        budget.record_authorization(
            ledger, experiment="e", limit=D("99.999999999999"), approved_by="t", instruction="t"
        )
        permit = budget.require_authorization(
            ledger,
            experiment="e",
            estimates={"u1": D("33.333333333333"), "u2": D("0.000000000001")},
            basis="t",
        )
        ledger.settle(
            experiment="e",
            unit="u1",
            amount=D("12.345678901234567"),
            model="claude-opus-5-5",
            source=budget.CostSource.PRICE_TABLE,
            source_ref="r",
        )
        ledger.reconcile_total(provider_total=D("12.3456789012345678"), reason="r", evidence="e")
        pilot = budget.estimate_from_pilot(
            [budget.Observation("g", D(cost)) for cost in ("1.111111", "2.222222", "9.999999")]
        )
        model = budget.CostModel(pilot)
        units = [budget.WorkUnit(f"t{n}/a0/c", f"t{n}", 0, "c", "g") for n in range(40)]
        plan = budget.admit_blocks(
            budget.group_into_blocks(units), model, cap=D("123.456789"), safety_margin=D("0.15")
        )
        rule = budget.HaltingRule(factor=D("1.37"))
        return (
            table.requests_cost("claude-haiku-5-5", usages),
            table.requests_cost("claude-fable-5-2", usages),
            table.cost_bounds("claude-haiku-5-5", budget.Usage.total(usages)),
            permit.total,
            ledger.balance(),
            ledger.experiment_balance("e"),
            pilot["g"].expected,
            pilot["g"].upper_confidence,
            budget.estimate_plan({"g": 7}, model).upper_total,
            plan.usable_cap,
            plan.reserved_total,
            plan.expected_total,
            len(plan.admitted),
            rule.evaluate(actual=D("7.777"), expected=D("5.555"), completed_units=3).threshold,
            budget.money_str(D("1.2300")),
        )

    normal = compute("normal")
    with decimal.localcontext() as context:
        context.prec = 2
        context.rounding = decimal.ROUND_DOWN
        hostile = compute("hostile")
        # The ambient context really is hostile to ordinary Decimal arithmetic.
        assert D("1.11") + D("2.22") == D("3.3")
    assert hostile == normal
    assert normal[0] == D("1.49082")
    assert normal[1] == D("11.8464")
    assert normal[4] == budget.Balance(
        granted=D("200.123456789012345678"),
        spent=D("12.3456789012345678"),
        reserved=D("0.000000000001"),
        available=D("187.777777887776777878"),
    )
    assert normal[9] == D("104.93827065")

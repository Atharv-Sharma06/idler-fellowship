"""Units, blocks and rectangular batches."""

from __future__ import annotations

from pathlib import Path

from cascadebench.runner import TaskSnapshot, make_units, plan_batches


def _tasks(n: int) -> list[TaskSnapshot]:
    return [
        TaskSnapshot(
            source=Path(f"/src/t{i}"),
            dir_name=f"t{i}",
            task_name=f"x/t{i}",
            digest=f"{i:064x}",
            path=Path(f"/snap/t{i}"),
        )
        for i in range(n)
    ]


def test_units_are_in_priority_order_and_ids_are_stable() -> None:
    units = make_units("exp", _tasks(2), ["a", "b"], 2)
    assert [(u.attempt, u.task.dir_name, u.condition) for u in units] == [
        (0, "t0", "a"), (0, "t0", "b"), (0, "t1", "a"), (0, "t1", "b"),
        (1, "t0", "a"), (1, "t0", "b"), (1, "t1", "a"), (1, "t1", "b"),
    ]  # fmt: skip
    again = make_units("exp", _tasks(2), ["a", "b"], 2)
    assert [u.unit_id for u in units] == [u.unit_id for u in again]
    assert len({u.unit_id for u in units}) == 8
    assert units[0].payload == {
        "experiment": "exp",
        "task": "0" * 64,
        "condition": "a",
        "attempt": 0,
    }


def test_batches_are_rectangles_with_each_pair_once() -> None:
    units = make_units("exp", _tasks(5), ["a", "b"], 3)
    batches = plan_batches(units, batch_size=2)
    covered = [u.unit_id for b in batches for u in b.units]
    assert sorted(covered) == sorted(u.unit_id for u in units)  # every unit exactly once
    for batch in batches:
        assert len(batch.tasks) <= 2
        pairs = [(u.task.digest, u.condition) for u in batch.units]
        assert len(pairs) == len(set(pairs))  # each (task, condition) at most once
        assert len(batch.units) == len(batch.tasks) * len(batch.conditions)  # rectangle
        assert len({u.task.digest for u in batch.units}) == len(batch.tasks)
    # Batches follow the priority order: every task's attempt 0 before any task's attempt 1.
    order = [u.priority for b in batches for u in b.units]
    assert order == sorted(order)


def test_blocks_are_never_split() -> None:
    units = make_units("exp", _tasks(3), ["a", "b", "c"], 1)
    for batch in plan_batches(units, batch_size=2):
        for task in batch.tasks:
            assert {u.condition for u in batch.units if u.task == task} == {"a", "b", "c"}


def test_partial_blocks_form_their_own_rectangles() -> None:
    units = make_units("exp", _tasks(3), ["a", "b"], 1)
    # t0 needs both conditions, t1 only "b", t2 both.
    remaining = [u for u in units if not (u.task.dir_name == "t1" and u.condition == "a")]
    batches = plan_batches(remaining, batch_size=10)
    shapes = [(tuple(t.dir_name for t in b.tasks), b.conditions) for b in batches]
    assert shapes == [(("t0",), ("a", "b")), (("t1",), ("b",)), (("t2",), ("a", "b"))]


def test_a_task_never_appears_twice_in_one_batch() -> None:
    units = make_units("exp", _tasks(1), ["a"], 4)
    batches = plan_batches(units, batch_size=10)
    assert len(batches) == 4
    assert [b.units[0].attempt for b in batches] == [0, 1, 2, 3]


def test_unit_for_lookup() -> None:
    units = make_units("exp", _tasks(2), ["a", "b"], 1)
    batch = plan_batches(units, batch_size=4)[0]
    assert batch.unit_for("1".rjust(64, "0"), "b").label == "t1/b/a0"
    assert batch.unit_for("f" * 64, "a") is None

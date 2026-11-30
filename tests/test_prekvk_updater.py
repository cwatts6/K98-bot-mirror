"""Offline acceptance of the packaged Pre-KVK pilot and restoration rules."""

from __future__ import annotations

import hashlib
from itertools import pairwise
import json
from pathlib import Path
import runpy
import subprocess

import pytest

from scripts import prepare_k98_update as update
from tests.updater_source_assertions import installed_tool_fixture

ROUTE = "upload_routes/prekvk_route.py"
ROOT = Path(__file__).resolve().parents[1]
BASE = "1" * 40
PILOT = "2" * 40
RESTORED = "3" * 40


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    folder, _ = installed_tool_fixture(tmp_path_factory.mktemp("pilot-tool"))
    manifest = json.loads((folder / "update-tool.json").read_bytes())
    for name, expected in manifest["files"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == expected
    return runpy.run_path(str(folder / "prepare_k98_update.py"))


@pytest.fixture(scope="module")
def snapshots():
    baseline = {
        p: (ROOT / p).read_bytes().replace(b"\r\n", b"\n") for p in update.P014_UPLOAD_PATHS
    }
    candidate = baseline.copy()
    # Both mirror and private histories carry these same reviewed source blobs.
    for snapshot, blob in (
        (baseline, "6b6c5c57af21b6f2eef56b68551dc4a7d8c120b3"),
        (candidate, "0d9385e21b6d7d81104d08fff039b70e5f55a32e"),
    ):
        snapshot[ROUTE] = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=ROOT)
    return {BASE: baseline, PILOT: candidate, RESTORED: baseline}


@pytest.mark.parametrize("before,target", [(BASE, PILOT), (PILOT, RESTORED)])
@pytest.mark.parametrize("crlf", [False, True])
def test_packaged_plan_preserves_pins_and_writes_only_route(
    reader, snapshots, before, target, crlf
):
    def installed(raw):
        return raw.replace(b"\n", b"\r\n") if crlf else raw

    def pins(revision):
        return {p: update.sha256(installed(raw)) for p, raw in snapshots[revision].items()}

    seed = {"AutomaticStartupPolicy.json": {"source_hashes": pins(before)}}
    plan, payload = reader["source_plan"](
        seed, before, target, [ROUTE], lambda rev, path: snapshots[rev].get(path)
    )
    assert plan["new_pins"] == pins(target)
    assert payload == {ROUTE: installed(snapshots[target][ROUTE])}
    assert seed["AutomaticStartupPolicy.json"]["source_hashes"] == pins(before)


@pytest.mark.parametrize("before,target", [(BASE, PILOT), (PILOT, RESTORED)])
@pytest.mark.parametrize("side", ["before", "target"])
@pytest.mark.parametrize("path", sorted(update.P014_UPLOAD_PATHS))
def test_changed_member_refuses_either_direction(reader, snapshots, before, target, side, path):
    changed_revision = before if side == "before" else target

    def read(rev, name):
        raw = snapshots[rev].get(name)
        return raw + b"x" if name == path and rev == changed_revision else raw

    with pytest.raises(ValueError, match="Protected protocol transition"):
        reader["source_plan"]({}, before, target, [ROUTE], read)


def prepare_pair(tools, archive_hash, previous, revisions, changes, read_blob, output):
    """Validate both generated packages, carrying the first package's exact seed forward."""
    from pathlib import PureWindowsPath

    from scripts.prepare_k98_release import validate_updater_manifest
    from services.export_execution_protocol import encode

    prepare = runpy.run_path(str(tools / "prepare_k98_update.py"))["prepare_update"]
    receipts = []
    for before, target in pairwise(revisions):
        policy = previous["AutomaticStartupPolicy.json"]
        policy_path = str(
            PureWindowsPath(policy["seed_plan"]["path"]).with_name("AutomaticStartupPolicy.json")
        )
        digest = update.sha256(encode(policy))
        observation = dict(
            seed=previous,
            gate=f"$policy='{policy_path}'\n$policyHash='{digest}'\n",
            bindings=dict(
                contract_verifier_sha256=archive_hash,
                before=before,
                target=target,
                root=r"C:\fixture",
                host="FIXTURE",
                sid="S-1-5-21-1-2-3-1001",
                old_policy=dict(Path=policy_path, SHA256=digest),
                old_plan=dict(Python=r"C:\fixture\python.exe", PythonSHA256="a" * 64),
            ),
        )
        result = prepare(observation, changes(before, target), read_blob, output / target, tools)
        path = Path(result["manifest"])
        manifest = json.loads(path.read_bytes())
        validate_updater_manifest(manifest)
        assert result["manifest_sha256"] == update.sha256(path.read_bytes())
        assert [s["kind"] for s in manifest["steps"]] == ["source", "seed", "start", "readiness"]
        for member in manifest["members"]:
            assert update.sha256((path.parent / member["name"]).read_bytes()) == member["sha256"]
        bindings = json.loads((path.parent / "ReleaseBindings.json").read_bytes())
        assert bindings["new_policy"]["flags"] == policy["flags"]
        assert bindings["new_policy"]["predecessor"]["policy_sha256"] == digest
        previous = {name: json.loads((path.parent / name).read_bytes()) for name in previous}
        assert previous["AutomaticStartupPolicy.json"]["source_hashes"][ROUTE] == update.sha256(
            read_blob(target, ROUTE)
        )
        receipts.append((result["release_id"], result["manifest_sha256"]))
    assert len({receipt[0] for receipt in receipts}) == 2
    return receipts


def initial_seed(tmp_path, monkeypatch, snapshot):
    from uuid import uuid4

    from core.export_release_seed import successor_seed
    from tests.test_export_release_seed import predecessor

    return {
        name: json.loads(raw)
        for name, raw in successor_seed(
            predecessor(tmp_path, monkeypatch),
            {p: update.sha256(raw) for p, raw in snapshot.items()},
            deployment_id=str(uuid4()),
            review_id=str(uuid4()),
            pipe_id=str(uuid4()),
        ).items()
    }


def test_prepare_complete_pilot_then_restoration(tmp_path, monkeypatch, snapshots):
    tools, archive = installed_tool_fixture(tmp_path)
    prepare_pair(
        tools,
        archive,
        initial_seed(tmp_path, monkeypatch, snapshots[BASE]),
        [BASE, PILOT, RESTORED],
        lambda _a, _b: [ROUTE],
        lambda rev, p: snapshots[rev].get(p),
        tmp_path,
    )


@pytest.mark.parametrize(
    "damage", ["missing_direction", "swapped", "changed_pin", "extra_history", "duplicate"]
)
def test_packaged_registry_requires_exact_reviewed_rules(tmp_path, monkeypatch, damage):
    registry = json.loads(
        Path(update.__file__).with_name("k98_update_transitions.json").read_bytes()
    )
    items = registry["transitions"]
    if damage == "missing_direction":
        items.pop()
    elif damage == "swapped":
        items[-2:] = items[-2:][::-1]
    elif damage == "changed_pin":
        items[-1]["members"][0]["before_sha256"] = "a" * 64
    elif damage == "extra_history":
        items[0]["members"][0]["after_sha256"] = "a" * 64
    else:
        items.append(items[-1])
    raw = json.dumps(registry, separators=(",", ":")).encode()
    assert len(raw) <= 232448
    monkeypatch.setattr(Path, "read_bytes", lambda _path: raw)
    with pytest.raises(ValueError):
        update.reviewed_transitions()

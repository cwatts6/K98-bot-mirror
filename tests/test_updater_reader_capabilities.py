from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts import prepare_k98_update as update
from scripts.validate_k98_update_compatibility import classify
from tests.test_update_application_compatibility import installed_manifest
from tests.updater_source_assertions import (
    before_a1a_hash,
    before_a1b_hash,
    before_contention_hash,
    before_d2a_hash,
    before_d2b_hash,
    before_d2c_hash,
    before_d2d_hash,
    before_d2e_hash,
    before_d2f_hash,
    before_d2g_hash,
    before_d2h_hash,
    before_d2i_hash,
    before_d2j_hash,
    before_d2k_hash,
    before_d2l_hash,
    before_d3_cleanup_hash,
    before_d3a_hash,
    before_d3b_hash,
    before_d3c_hash,
    before_d3d_hash,
    before_d3e_hash,
    before_d3g_hash,
    before_event_delivery_hash,
    before_finalisation_hash,
    before_monitoring_hash,
    before_p011_hash,
    before_portable_fingerprint_hash,
    before_procconfig_admission_hash,
    before_settlement_hash,
    before_startup_evidence_hash,
    before_startup_foundations_hash,
    historical_runtime_hash,
)

BEFORE, AFTER = "a" * 40, "b" * 40
PROTOCOL = "services/export_execution_protocol.py"
READER = "services/export_reader_protocol.py"


@pytest.fixture
def transition(monkeypatch):
    before = {PROTOCOL: b"old\n"}
    after = {PROTOCOL: b"new\n", READER: b"reader\n"}
    policy = [
        dict(
            id="fixture",
            members=[
                dict(
                    path=p,
                    before_sha256=update.sha256(before[p]) if p in before else None,
                    after_sha256=update.sha256(after[p]),
                )
                for p in after
            ],
        )
    ]
    monkeypatch.setattr(update, "reviewed_transitions", lambda: policy)
    return before, after, lambda c, p: (before if c == BEFORE else after).get(p)


def test_exact_protocol_bundle_updates_pins_and_preserves_predecessor(transition):
    before, after, read = transition
    previous = {
        "AutomaticStartupPolicy.json": {
            "source_hashes": {PROTOCOL: update.sha256(before[PROTOCOL])}
        }
    }
    original = deepcopy(previous)
    plan, payload = update.source_plan(previous, BEFORE, AFTER, list(after), read)
    assert previous == original
    assert plan["new_pins"][READER] == update.sha256(after[READER])
    assert plan["new_pins"][PROTOCOL] == update.sha256(after[PROTOCOL])
    assert payload == after


@pytest.mark.parametrize("damage", ["wrong-old", "wrong-new", "missing-peer", "partial-inventory"])
def test_unreviewed_or_partial_protocol_bundle_is_refused(transition, damage):
    before, after, read = transition
    previous = {
        "AutomaticStartupPolicy.json": {
            "source_hashes": {PROTOCOL: update.sha256(before[PROTOCOL])}
        }
    }
    paths = list(after)
    if damage == "wrong-old":
        before[PROTOCOL] = b"other"
    if damage == "wrong-new":
        after[PROTOCOL] = b"other"
    if damage == "missing-peer":
        del after[READER]
    if damage == "partial-inventory":
        paths.remove(READER)
    with pytest.raises(ValueError, match="transition"):
        update.source_plan(previous, BEFORE, AFTER, paths, read)


def test_registry_matches_delivered_protocol_and_is_not_target_metadata():
    root = Path(update.__file__).resolve().parents[1]
    expected = {}
    from tests.updater_source_assertions import (
        before_admission_hash,
        before_catalog_cleanup_hash,
        before_d5_qualification_hash,
        before_observer_hash,
        before_p013_hash,
        before_p014_hash,
        before_p015_hash,
        before_p016_hash,
        before_p016_render_hash,
        before_p02_maintenance_hash,
        before_running_verification_hash,
    )

    for transition in update.reviewed_transitions():
        if transition["id"] in {"prekvk_pilot_route_v1", "prekvk_restore_route_v1"}:
            side = (
                "after_sha256" if transition["id"] == "prekvk_pilot_route_v1" else "before_sha256"
            )
            for member in transition["members"]:
                raw = (root / member["path"]).read_bytes().replace(b"\r\n", b"\n")
                assert update.sha256(raw) == member[side], member["path"]
            continue
        if transition["id"] == update.P02_CATALOG_TRANSITION:
            assert {m["path"] for m in transition["members"]} == update.P02_CATALOG_PATHS
            for member in transition["members"]:
                # Authenticate the candidate before comparing its exact retained
                # predecessor; production transition hashes are immutable.
                assert before_observer_hash(root, member["path"]) == member["after_sha256"]
                assert before_catalog_cleanup_hash(root, member["path"]) == member["before_sha256"]
            continue
        if transition["id"] == update.P02_VERIFICATION_TRANSITION:
            assert {m["path"] for m in transition["members"]} == update.P02_VERIFICATION_PATHS
            for member in transition["members"]:
                assert before_catalog_cleanup_hash(root, member["path"]) == member["after_sha256"]
                assert (
                    before_running_verification_hash(root, member["path"])
                    == member["before_sha256"]
                )
            continue
        if transition["id"] == update.P02_ADMISSION_TRANSITION:
            assert {m["path"] for m in transition["members"]} == update.P02_ADMISSION_PATHS
            for member in transition["members"]:
                assert (
                    before_running_verification_hash(root, member["path"]) == member["after_sha256"]
                )
                assert before_admission_hash(root, member["path"]) == member["before_sha256"]
            continue
        if transition["id"] == update.P02_QUALIFIED_TRANSITION:
            # This is a complete direct jump from the deployed D6 image, not
            # the next link in the older linear histories checked below.
            # Authenticate both real endpoints without rebasing those histories.
            from tests.test_p02_qualified_release import blobs

            data = blobs()
            assert {m["path"] for m in transition["members"]} == (
                update.P02_QUALIFIED_COMPATIBILITY_PATHS
            )
            for member in transition["members"]:
                raw = data.get(("old", member["path"]))
                old_hash = update.sha256(raw.replace(b"\r\n", b"\n")) if raw is not None else None
                assert old_hash == member["before_sha256"]
                assert before_admission_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == update.D4_CONTRACT_TRANSITION:
            # The combined installed-to-D4 jump spans the historical chains below.
            # Authenticate its complete current image independently, retaining
            # every older chain assertion rather than rebasing those histories.
            assert {m["path"] for m in transition["members"]} == update.P02_D4_COMBINED_PATHS
            for member in transition["members"]:
                assert before_d5_qualification_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == update.D5_CONTRACT_TRANSITION:
            assert {m["path"] for m in transition["members"]} == update.P02_D5_COMBINED_PATHS
            for member in transition["members"]:
                assert before_p02_maintenance_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == "p02_maintenance_compatibility_v1":
            assert {
                m["path"] for m in transition["members"]
            } == update.P02_MAINTENANCE_COMPATIBILITY_PATHS
            for member in transition["members"]:
                # This authenticates the current bytes before exposing the
                # immutable predecessor, including None for newly added files.
                assert before_p02_maintenance_hash(root, member["path"]) == member["before_sha256"]
            continue
        d3_successors = {
            "p02_d3_cleanup_custody_v1": before_d3_cleanup_hash,
            "p02_d3c_import_maintenance_v1": before_d3c_hash,
            "p02_d3d_configuration_maintenance_v1": before_d3d_hash,
            "p02_d3e_player_report_maintenance_v1": before_d3e_hash,
            "p02_d3g_final_report_maintenance_v1": before_d3g_hash,
        }
        if transition["id"] in d3_successors:
            # Each bridge authenticates the delivered successor before exposing
            # the immutable predecessor. Do not feed newer families into the
            # original pre-D3 terminal-image comparison below.
            for member in transition["members"]:
                d3_successors[transition["id"]](root, member["path"])
            continue
        if transition["id"] == "p02_d3b_maintenance_ownership_v1":
            for member in transition["members"]:
                before_d3b_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d3a_file_ownership_v1":
            for member in transition["members"]:
                before_d3a_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2l_operation_policy_v1":
            for member in transition["members"]:
                before_d2l_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2k_holder_diagnostics_v1":
            for member in transition["members"]:
                before_d2k_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2j_observation_dispatch_v1":
            for member in transition["members"]:
                before_d2j_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2i_sql_lifecycle_v1":
            for member in transition["members"]:
                before_d2i_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2h_season_observation_v1":
            for member in transition["members"]:
                before_d2h_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2g_recovery_pool_observation_v1":
            for member in transition["members"]:
                before_d2g_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2f_queue_observation_v1":
            for member in transition["members"]:
                before_d2f_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2e_config_observation_v1":
            for member in transition["members"]:
                before_d2e_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2d_unowned_hold_observation_v1":
            for member in transition["members"]:
                before_d2d_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2c_sql_setup_custody_v1":
            for member in transition["members"]:
                before_d2c_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2b_profile_sql_custody_v1":
            for member in transition["members"]:
                before_d2b_hash(root, member["path"])
            continue
        if transition["id"] == "p02_d2a_connection_selection_v1":
            for member in transition["members"]:
                before_d2a_hash(root, member["path"])
            continue
        if transition["id"] == "p021_observer_snapshots_v1":
            from tests.updater_source_assertions import before_phase1_hash

            for member in transition["members"]:
                assert before_phase1_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == "p02_phase1_sql_exports_v1":
            for member in transition["members"]:
                assert before_d2a_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p016_personal_stats_render_submission_v1":
            for member in transition["members"]:
                assert before_d2a_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p016_personal_stats_ownership_v1":
            for member in transition["members"]:
                assert (
                    before_p016_render_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "p015_calendar_ownership_v1":
            for member in transition["members"]:
                assert before_p016_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p014_upload_outcomes_optional_io_v1":
            for member in transition["members"]:
                assert before_p015_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] in {"p013_passive_health_v1", "p013_health_archive_v1"}:
            for member in transition["members"]:
                assert before_p014_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p012a_recoverable_reports_v1":
            for member in transition["members"]:
                assert before_p013_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p012a_evidence_contract_v1":
            for member in transition["members"]:
                assert before_p013_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "p012a_report_correction_v1":
            from tests.updater_source_assertions import before_p012a_contract_hash

            for member in transition["members"]:
                assert (
                    before_p012a_contract_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "p012a_evidence_bundle_v1":
            from tests.updater_source_assertions import before_p012a_correction_hash

            for member in transition["members"]:
                assert (
                    before_p012a_correction_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] in {"startup_evidence_custody_v1", "p011_startup_outcomes_v1"}:
            from tests.updater_source_assertions import before_p012a_hash

            for member in transition["members"]:
                assert before_p012a_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] in {"request_settlement_v1", "request_settlement_from_p03a1_v1"}:
            for member in transition["members"]:
                assert (
                    before_startup_evidence_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "application_schema_portable_v1":
            # This exact bundle follows the intervening reviewed releases.
            # Authenticate both ends and retain the older history assertions.
            for member in transition["members"]:
                path = member["path"]
                assert before_settlement_hash(root, path) == member["after_sha256"], path
                assert before_portable_fingerprint_hash(root, path) == member["before_sha256"], path
                if path in expected:
                    assert historical_runtime_hash(root, path) == expected[path], path
            continue
        if transition["id"] == "p1_mge_finalisation_v1":
            for member in transition["members"]:
                assert before_p011_hash(root, member["path"]) == member["after_sha256"], member[
                    "path"
                ]
            continue
        if transition["id"] == "checkpoint_observation_lifecycle_v1":
            for member in transition["members"]:
                assert (
                    before_settlement_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "coordination_lifecycle_v1":
            from tests.updater_source_assertions import before_health_activity_hash

            for member in transition["members"]:
                assert before_health_activity_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == "health_activity_completion_v1":
            from tests.updater_source_assertions import (
                before_checkpoint_observation_hash,
            )

            for member in transition["members"]:
                assert (
                    before_checkpoint_observation_hash(root, member["path"])
                    == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "procconfig_admission_recovery_v1":
            from tests.updater_source_assertions import (
                before_coordination_lifecycle_hash,
            )

            for member in transition["members"]:
                assert (
                    before_coordination_lifecycle_hash(root, member["path"])
                    == member["after_sha256"]
                )
            continue
        if transition["id"] == "p1_mge_a1b_v1":
            for member in transition["members"]:
                assert (
                    before_finalisation_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "p1_mge_a1a_v1":
            for member in transition["members"]:
                assert before_a1b_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == "p1_mge_lifecycle_v1":
            for member in transition["members"]:
                assert before_a1a_hash(root, member["path"]) == member["after_sha256"]
            continue
        if transition["id"] == "p1_monitoring_reliability_v1":
            for member in transition["members"]:
                assert (
                    before_procconfig_admission_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "p1_event_delivery_v1":
            for member in transition["members"]:
                assert (
                    before_monitoring_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] == "startup_cache_foundations_v1":
            # This exact successor has its own complete-bundle admission tests.
            # Keep the historical predecessor chain below unchanged.
            for member in transition["members"]:
                assert (
                    before_event_delivery_hash(root, member["path"]) == member["after_sha256"]
                ), member["path"]
            continue
        if transition["id"] in {
            "report_timeout_monitor_v1",
            "recovery_receipt_roundtrip_v1",
            "pipeline_decision_bound_v1",
            "authority_diagnostic_capture_v1",
            "export_contention_handoff_v1",
            "event_cache_readiness_v1",
        }:
            # This successor follows P0's separately reviewed release policies.
            # Prove its delivered image and bridge backwards through P0 before
            # comparing it with the older registry's terminal images.
            for member in transition["members"]:
                path = member["path"]
                actual = before_startup_foundations_hash(root, path)
                if transition["id"] not in {
                    "export_contention_handoff_v1",
                    "event_cache_readiness_v1",
                }:
                    actual = before_contention_hash(root, path)
                assert actual == member["after_sha256"], path
                if path in expected:
                    assert historical_runtime_hash(root, path) == expected[path]
            continue
        for member in transition["members"]:
            path = member["path"]
            if path in expected:
                # Alternate predecessors may converge on the same image; later
                # releases must continue from that image, not replace it blindly.
                assert expected[path] in {
                    member["before_sha256"],
                    member["after_sha256"],
                }
            expected[path] = member["after_sha256"]
    for path, checksum in expected.items():
        assert historical_runtime_hash(root, path) == checksum
    with pytest.raises(ValueError, match="contract change"):
        update.check_source_only(["scripts/k98_update_transitions.json"])


def test_candidate_registry_change_requires_installed_updater_upgrade():
    installed = installed_manifest()
    result = classify(
        BEFORE,
        AFTER,
        ["commands/example.py"],
        lambda c, p: c.encode(),
        installed,
        registry_sha256="f" * 64,
    )
    assert result["classification"] == "UPDATER_UPGRADE_REQUIRED"
    assert "scripts/k98_update_transitions.json" in result["updater_members"]


def additive_fixture():
    table = dict(
        schema="KVK",
        name="HistoryFixture",
        columns=[dict(name="ID", type="int", nullable=False, collation=None)],
        primary_key=dict(name="PK_HistoryFixture", columns=["ID"]),
        unique_keys=[],
        checks=[],
        foreign_keys=[],
    )
    profile = dict(
        version=1,
        profile="additive_tables_v1",
        migration_id="20261013_901_fixture",
        database_collation="Latin1_General_CI_AS",
        tempdb_collation="Latin1_General_CI_AS",
        compatibility_level=160,
        tables=[table],
        requires=[],
    )
    raw = json.dumps(profile).encode()
    description = dict(
        version=1,
        profile="additive_tables_v1",
        bot_predecessors=[BEFORE],
        sql_commit=AFTER,
        migrations=[dict(id=profile["migration_id"], sha256=update.sha256(raw))],
    )
    files = {"deploy/" + p: p.encode() for p in (*update.SQL_TOOLS, "SqlDeploy.TableRelease.ps1")}
    files["migrations/" + profile["migration_id"] + ".release.json"] = raw
    return description, profile, files


def test_additive_profile_packages_pinned_runner_and_declaration_without_sql_text():
    d, p, files = additive_fixture()
    assert update.combined_description(json.dumps(d).encode(), BEFORE) == d
    bindings, payload = update.combined_payload(d, files.get)
    assert "SqlDeploy.TableRelease.ps1" in payload
    assert len(payload) == 4
    assert bindings["profiles"][0]["sha256"] == d["migrations"][0]["sha256"]


@pytest.mark.parametrize(
    "damage",
    [
        "protected",
        "duplicate",
        "raw-sql",
        "identifier",
        "wrong-profile",
        "missing-runner",
        "wrong-hash",
    ],
)
def test_additive_acquisition_rejects_unsafe_or_unbound_profile(damage):
    d, p, files = additive_fixture()
    protected = []
    if damage == "protected":
        protected = ["KVK.HistoryFixture"]
    if damage == "duplicate":
        p["tables"] *= 2
    if damage == "raw-sql":
        p["tables"][0]["sql"] = "DROP TABLE dbo.Example"
    if damage == "identifier":
        p["tables"][0]["name"] = "Bad]; DROP TABLE X"
    if damage == "wrong-profile":
        p["profile"] = "module_grants_v1"
    if damage == "missing-runner":
        del files["deploy/SqlDeploy.TableRelease.ps1"]
    raw = json.dumps(p).encode()
    files["migrations/" + p["migration_id"] + ".release.json"] = raw
    d["migrations"][0]["sha256"] = update.sha256(raw) if damage != "wrong-hash" else "f" * 64
    with pytest.raises(ValueError):
        update.combined_payload(d, files.get, protected_objects=protected)

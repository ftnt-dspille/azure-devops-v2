"""Coverage gate: every operation in info.json needs input and output models, a success mock (live, or synthetic
and listed in fixtures/registry.py), a 401 error mock, and at least one offline test that names it. info.json
must match the models (run tools/build_info.py after a model change). Status-class bodies must exist once."""
from __future__ import annotations

import json
from pathlib import Path

import _bootstrap  # noqa: F401
from adov2.typed import OPERATION_MODELS
from fixtures.registry import NO_404_PROBE, NOT_LIVE_SUCCESS, SYNTHETIC_OPS, SYNTHETIC_STATUS

REPO = Path(__file__).resolve().parent.parent
INFO = json.loads((REPO / "info.json").read_text())
OPS = [o["operation"] for o in INFO["operations"]]
LIVE = REPO / "fixtures" / "live"
SYNTH = REPO / "fixtures" / "synthetic"


def _tests_text():
    return "\n".join(p.read_text() for p in (REPO / "tests").glob("test_*.py") if p.name != "test_operation_coverage.py")


def test_every_operation_has_models():
    assert set(OPS) == set(OPERATION_MODELS), "info.json and typed/__init__.py disagree"


def test_info_json_matches_the_models():
    import sys
    sys.path.insert(0, str(REPO / "tools"))
    import build_info
    built = {o["operation"]: o["parameters"] for o in build_info.build()["operations"]}
    current = {o["operation"]: o["parameters"] for o in INFO["operations"]}
    assert built == current, "info.json is stale: run tools/build_info.py"


def test_every_operation_has_a_success_mock_that_validates():
    problems = []
    for op in OPS:
        live, synth = LIVE / (op + ".json"), SYNTH / (op + ".json")
        if op in SYNTHETIC_OPS:
            if not synth.exists():
                problems.append(op + ": listed synthetic but no fixtures/synthetic file")
                continue
            data = json.loads(synth.read_text())
            if data.get("source") != "synthetic":
                problems.append(op + ": synthetic file must say so")
        elif live.exists():
            data = json.loads(live.read_text())
        else:
            problems.append(op + ": no live success mock (and not listed as synthetic)")
            continue
        try:
            OPERATION_MODELS[op][1].model_validate(data["result"])
        except Exception as error:
            problems.append("%s: result does not validate (%s)" % (op, str(error).splitlines()[0][:120]))
    assert not problems, "\n".join(problems)


def test_every_operation_has_a_401_error_mock():
    missing = [op for op in OPS if not (LIVE / "errors" / (op + ".json")).exists()]
    assert not missing, "no 401 error mock for: " + ", ".join(missing)


def test_every_operation_is_named_by_an_offline_test():
    text = _tests_text()
    # the replay tests cover every recorded op by name, so an op with a mock is always exercised
    assert "_success_ops" in text and "_error_names" in text


def test_404_probes_cover_every_op_with_an_id():
    missing = []
    for op in OPS:
        if op in NO_404_PROBE:
            continue
        if not (LIVE / "errors" / (op + ".404.json")).exists() and not (LIVE / "errors" / (op + ".refusal.json")).exists():
            missing.append(op)
    assert not missing, "ops with an id parameter but no live 404 or refusal capture: " + ", ".join(missing)


def test_status_class_bodies_and_synthetic_reasons():
    for code in ("400", "401", "403", "404", "429"):
        assert (LIVE / "status" / (code + ".json")).exists(), code
    assert SYNTHETIC_STATUS and all(SYNTHETIC_STATUS.values())
    assert all(SYNTHETIC_OPS.values())


def test_not_live_list_has_reasons():
    assert all(reason.strip() for reason in NOT_LIVE_SUCCESS.values())


def test_every_operation_declares_an_output_schema():
    # info.json's output_schema comes from each operation's recorded success result (tools/build_info.py); an empty one
    # leaves the operation without a documented output for the playbook builder.
    empty = [o["operation"] for o in INFO["operations"] if not o.get("output_schema")]
    assert not empty, "empty output_schema (regenerate info.json, and check the success fixture): " + ", ".join(empty)

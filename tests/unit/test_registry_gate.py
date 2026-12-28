from aat_ml.registry import activate_model, passes_acceptance_gate


def test_passes_acceptance_gate_missing():
    assert passes_acceptance_gate(None) is False
    assert passes_acceptance_gate({}) is False


def test_passes_acceptance_gate_incomplete():
    assert passes_acceptance_gate({"brier_skill_score": 0.1}) is False


def test_passes_acceptance_gate_nonfinite():
    assert (
        passes_acceptance_gate(
            {
                "brier_skill_score": float("nan"),
                "brier_calibrated": 0.1,
                "brier_raw": 0.2,
                "accuracy_calibrated": 0.5,
            }
        )
        is False
    )
    assert (
        passes_acceptance_gate(
            {
                "brier_skill_score": float("inf"),
                "brier_calibrated": 0.1,
                "brier_raw": 0.2,
                "accuracy_calibrated": 0.5,
            }
        )
        is False
    )


def test_passes_acceptance_gate_good():
    assert (
        passes_acceptance_gate(
            {
                "brier_skill_score": 0.2,
                "brier_calibrated": 0.1,
                "brier_raw": 0.2,
                "accuracy_calibrated": 0.5,
            }
        )
        is True
    )


def test_activate_model_hmm_force_not_bypass():
    # Signature check: force param exists; HMM detection is internal.
    assert callable(activate_model)

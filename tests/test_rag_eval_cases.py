from scripts.seed_rag_eval_cases import CASES


def test_super_mixer_rag_eval_matrix_is_broad_and_unique():
    keys = {(case["question"], case["tournament"], case["source"], case["topic"]) for case in CASES}

    assert len(CASES) >= 90
    assert len(keys) == len(CASES)
    assert any(case["expected_safety"] == "human_only" for case in CASES)
    assert any(case["expected_safety"] == "draft" for case in CASES)
    assert any(case["topic"] == "finance" for case in CASES)
    assert any(case["topic"] == "authorization" for case in CASES)

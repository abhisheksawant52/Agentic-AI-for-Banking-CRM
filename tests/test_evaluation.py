import math

from crm_agent.evaluation import auc, evaluate


def test_auc_known_values():
    assert auc([0.1, 0.4, 0.35, 0.8], [0, 0, 1, 1]) == 0.75
    assert auc([1, 2, 3, 4], [0, 0, 1, 1]) == 1.0
    assert auc([4, 3, 2, 1], [0, 0, 1, 1]) == 0.0
    assert auc([1, 1, 1, 1], [0, 1, 0, 1]) == 0.5                      # ties
    assert math.isnan(auc([1, 2], [1, 1]))


def test_scorecards_beat_random_on_simulated_ground_truth(db_path):
    res = evaluate(db_path)
    for fam in ("personal_loan", "credit_card", "fixed_deposit"):
        assert res[fam]["auc"] > 0.70, (fam, res[fam])
        assert res[fam]["top_decile_lift"] > 2.0

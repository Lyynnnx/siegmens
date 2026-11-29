"""The balance dials must be reconfigurable from the environment at startup."""

import os
import subprocess
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]


def run_with_env(env_overrides, snippet):
    """Import the controller in a fresh process so startup-time dials apply."""
    env = dict(os.environ)
    env.update(env_overrides)
    env.pop("BASE_URL", None)
    result = subprocess.run(
        [sys.executable, "-c", snippet],
        cwd=str(CODE_DIR), env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


class TestConfigurableDials:

    def test_defaults_are_unchanged(self):
        from controller import DeviceCatalog
        from controller.Scoring import HarmLedger

        assert HarmLedger.FATAL_DOSE == 20.0
        assert HarmLedger.PRESENCE_FLOOR == 0.05
        assert HarmLedger.TRAPPED_MULTIPLIER == 2.0
        assert HarmLedger.NEAR_MISS_PENALTY == 4.0
        assert DeviceCatalog.EGRESS_SCALE == 1.0
        assert DeviceCatalog.HAZARD_THRESHOLDS["human_presence"] == 0.6

    def test_scoring_dials_read_from_env(self):
        out = run_with_env(
            {"SCORING_FATAL_DOSE": "5", "SCORING_PRESENCE_FLOOR": "0.3",
             "SCORING_TRAPPED_MULTIPLIER": "3", "SCORING_NEAR_MISS_PENALTY": "9"},
            "from controller.Scoring import HarmLedger as H;"
            "print(H.FATAL_DOSE, H.PRESENCE_FLOOR, H.TRAPPED_MULTIPLIER, H.NEAR_MISS_PENALTY)",
        )
        assert out == "5.0 0.3 3.0 9.0"

    def test_presence_threshold_and_egress_read_from_env(self):
        out = run_with_env(
            {"HAZARD_HUMAN_PRESENCE": "0.2", "EGRESS_SCALE": "2.5"},
            "from controller import DeviceCatalog as D;"
            "print(D.HAZARD_THRESHOLDS['human_presence'], round(D.egress_gain('evac_light'), 3))",
        )
        assert out == "0.2 0.75"

    def test_invalid_value_falls_back_to_default(self):
        out = run_with_env(
            {"SCORING_FATAL_DOSE": "not-a-number"},
            "from controller.Scoring import HarmLedger as H; print(H.FATAL_DOSE)",
        )
        assert out == "20.0"

    def test_lower_fatal_dose_kills_sooner(self):
        """The dial must change outcomes, not just the reported number."""
        snippet = (
            "from controller.Controller import SensorController;"
            "from controller.DataCenterModel import DataCenter;"
            "c = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1));"
            "c.reset(seed=1, events=False);"
            "c.apply_causal_update('rack1-top-proximity', 1.0, push=False);"
            "[ (c.apply_causal_update('rack1-top-oxygen', 8.0, push=False),"
            "   c.apply_causal_update('rack1-bottom-oxygen', 8.0, push=False),"
            "   c.tick(steps=1, push=False)) for _ in range(6) ];"
            "print(c.evaluate()['fatalities'])"
        )
        assert run_with_env({"SCORING_FATAL_DOSE": "3"}, snippet) == "1"
        assert run_with_env({"SCORING_FATAL_DOSE": "500"}, snippet) == "0"

    def test_capabilities_reports_live_values(self):
        out = run_with_env(
            {"SCORING_FATAL_DOSE": "7", "EGRESS_SCALE": "0.5"},
            "from controller.Controller import SensorController;"
            "from controller.DataCenterModel import DataCenter;"
            "c = SensorController(DataCenter(team_id=1, racks=1, servers_per_rack=1));"
            "s = c.capabilities()['scoring'];"
            "print(s['fatal_dose'], s['egress_scale'])",
        )
        assert out == "7.0 0.5"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=9254b5af976cfb75371920fd26bce18745d532aefeb0daf27fec3848fe3c4a719dfc51417a87cfe4333048dc6f2dd6887505e4048724f15f415d52cb4474ac03 sig=OwMs7+y/MDCx5bMvdpHFryT7DPkk3S6lGC3ZHp5BE3lmP8lZRKM0z7CD5mDfEA2d76L6T3DuoGLXXUR9Dn8ZnFiqu9M+dgRd9vLUVW2VXn7TLr8IAJHhgsMriRLoP/OqWzyE1IJfPXgFOBmh//LZF2i9OkzlyiaUVEfLrLS+SKA5wWv90na3PHi3v393nTbC9SPot/UlG6d9GU044K65jZ+BGEarH8FLWGv54YDh8atStv6ugkVvKXXYRlHWmbZMiPKuzU9MvK2lHmQcFzmZnS1x0Vh2HDntwqA47qTmtkyxVyGjN/wG8GP6CaJD56uAzePMYc+N7jm1VgsATVDFNz2W/l2Mds50MI85DDuQFPni+JqLd8tmuqRitc4Sfx8uogb1rDguCC487M4COxiQVls/XyUVFOP2BOaBtMjAx0qo4hDLQbMJTgh5p4vUUl8Z6YO84oGxVWz/7gqy7lqqz7WIFZzO2DtQLUZxsOMhSjozJ2dk5Ge4CUHEucEU5RO8dEa6cGxd+5/zRe7Nlayt5kF1QR3RrBP+UjdNXMGxbsEE+3zGUlAADc8PWIiMIRO8PJP04TdXQWaLwXASYGdYJfbR8f6vVlf2g50B7YYkE3oPOQFAPly+SS2wt71xFCK7wc88+aKlDi8ERrgSRAxUWrwvS61H72q6DL3s+ExrONHA1+hFHCE8lFIp5qk9IXDhodpCbdOOTQX78aECrujulx7OrEqi1g6GK4pZq38OaK8AM0cbtqUoLsAkdF4215OG5DB0dtJI/zAsCon16J0X+4NweKKGykTa55RsMiAJu/D6/l3ernowXtMBFfTxUs+KIvHRuHlDFpGDzDPLMf4sU7Tqfnr4qeyw3e1qnamuTW0agyp+2KUw81LyYRkFE/8+VmyWyK0q65YkVf8t8lt77MYpKkg3lis2+dW5MiP+Utuy+zYA2WKn41VWfcWsmQRtr1L7oKb9y17ziHLVCWl+DyrreTL8zsEGTv8NqkO5qFknls1ubH9VsVuJMb7jriGqglZReYotSVPGdG5FvDDiGneywlzeyGhmy8iRrVZnWPfpV22L92u+JQ8t9rURNN8fIkbcZJTCN43nsGxSq7F02IFSdim4nMRFfezED7y3dMO/gK+wA8A3uZneSE3i1wzI03S2+LgAQti5ihGrdAZ46JW/SVa4U04qPm16HhjqQquMxL6eD6oT+nRXL38o5IIjIFbPyRxFtFe1b8XUqXRp1Nw/kEaiCrvXX4d6xSCWRFUuUzqQLLgPQyN9zLKXxLVpnPHV9DRDCzrqWhXjnGHM3pxVTMGh44zGxs5Fh2oDjggifSeT91G91BI4haMsvmfONyqbgPu1tymQR31RE7C15g==

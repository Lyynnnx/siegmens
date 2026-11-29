import os
import tempfile

import controlller_app
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controlller_app import app

AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}


class TestControllerTickAndAudit:

    def test_tick_progresses_towards_baseline(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            audit_path = tf.name

        try:
            dc = DataCenter(team_id=1, racks=1, servers_per_rack=1)
            controller = SensorController(dc, audit_log_path=audit_path)
            controller.register_sensor("rack1-top-temperature", "temperature", "http://sensor:5000")

            controller.apply_causal_update("rack1-top-temperature", 400.0, push=False)
            before = controller.simulation_state()["state"]["rack1-top-temperature"]

            result = controller.tick(steps=2, push=False)
            assert "error" not in result

            after = controller.simulation_state()["state"]["rack1-top-temperature"]
            assert after < before
        finally:
            if os.path.exists(audit_path):
                os.remove(audit_path)

    def test_audit_events_persist_to_disk(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            audit_path = tf.name

        try:
            dc = DataCenter(team_id=1, racks=1, servers_per_rack=1)
            controller = SensorController(dc, audit_log_path=audit_path)
            controller.register_sensor("rack1-top-proximity", "proximity", "http://sensor:5000")

            controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
            controller.command_actuator("rack1-alarm", 1.0)
            controller.command_actuator("rack1-gas_pump", 1.0)

            with open(audit_path, "r", encoding="utf-8") as f:
                lines = [line for line in f.readlines() if line.strip()]

            assert len(lines) >= 1
        finally:
            if os.path.exists(audit_path):
                os.remove(audit_path)


class TestControllerApiAuth:

    def setup_method(self):
        self.client = app.test_client()

    def test_rejects_unauthorized_request(self):
        resp = self.client.get("/simulation/state")
        assert resp.status_code == 401

    def test_allows_authorized_request(self):
        resp = self.client.get("/simulation/state", headers=AUTH)
        assert resp.status_code == 200

    def test_rejects_old_placeholder_and_near_miss_tokens(self):
        token = os.environ["CONTROLLER_AUTH_TOKEN"]
        for bad in ("secret", token[:-1], token + "x", ""):
            resp = self.client.get("/simulation/state", headers={"Authorization": f"Bearer {bad}"})
            assert resp.status_code == 401, bad

    def test_rejects_invalid_simulate_payload(self):
        resp = self.client.post(
            "/simulate/update",
            json={"sensor_name": "rack1-top-temperature", "value": "x"},
            headers=AUTH,
        )
        assert resp.status_code == 400

    def test_rejects_invalid_sensor_name_shape(self):
        resp = self.client.post(
            "/simulate/update",
            json={"sensor_name": "invalid", "value": 1.0},
            headers=AUTH,
        )
        assert resp.status_code == 400

    def test_rejects_invalid_actuator_value_domain(self):
        resp = self.client.post(
            "/actuator/rack1-alarm/command",
            json={"value": 0.2},
            headers=AUTH,
        )
        assert resp.status_code == 400

    def test_guardrail_events_export_jsonl(self):
        resp = self.client.get(
            "/guardrail/events/export?format=jsonl&limit=10",
            headers=AUTH,
        )
        assert resp.status_code == 200
        assert resp.json["format"] == "jsonl"

    def test_rate_limit_enforced(self):
        original_limit = controlller_app.RATE_LIMIT_PER_MIN
        original_buckets = dict(controlller_app.RATE_LIMIT_BUCKETS)
        try:
            controlller_app.RATE_LIMIT_PER_MIN = 1
            controlller_app.RATE_LIMIT_BUCKETS.clear()

            first = self.client.get("/simulation/state", headers=AUTH)
            second = self.client.get("/simulation/state", headers=AUTH)

            assert first.status_code == 200
            assert second.status_code == 429
        finally:
            controlller_app.RATE_LIMIT_PER_MIN = original_limit
            controlller_app.RATE_LIMIT_BUCKETS.clear()
            controlller_app.RATE_LIMIT_BUCKETS.update(original_buckets)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=bb588b48dd3aed1c1b0bc892da595b9b7a57cc12e7bb12ad8463929308af3593b32fbf2f38b274666ab17e0f3d33eedfc5d27fbd24325ee099afa1bb2918c295 sig=UV2QOsqLZ1OLdY9VQMxLp7CqAKgcMw4xaYso/doXEXY2AA0AqgNScCo6Yots+dWbuy0aL2k9F/KcgszbQisL3xNAp+FMKh4eQEr7Fel6FNvLb3WcQmFsEPaRNh5hbxaTxegi5eCFC12ktiLgd8gBEkPGmW9Ly7QHwr+rVWxpOH2+DTG6+UUuONGo0V0QDIbHPaq+Z9CxQh+KGpF4ln7eZgx+6Sp9BIpNttgJrsatMgFamHB1AZJ4EfTVdKTTs/r5a2yzL3zcKR8K/cUEeI4U24EJnax058rXC4HWk2Q6QsLNjvLX02dmcCV4mJV1XvcuysubSO4dRmCHZYU7tNsW1aT/vy0ffMa48WvXzgq6ndQB2g3RGL6DpxmRtgmdhLmlGV4blYii8vUoyKyA66VywEr0w1uOHMh0kLVk9aPa8GFERNF+4xIpzUwLRdxJC3er63++qEwLDtdLyOE4yVqrBs7jo4fGnLPTKE++LBBmGoIYKTr3jmv4fh4aRBPfZOdSVvOunVoVI0Utv+RCrEUcfKI52LITh5Z0QgQpWGmjkP2ESkguwp3GvStC7brbVXcLYermoosAAJgmV3mNv4QjFFq7i40I5OdcQlQDkRrmwTPH4tL4YU2s11SHfQDhRDyGQ23nowCIRxfD2TomRxmfKxNN3KFMm3MmrKQhJVTxTxQ7GxiwIQHLpTnOv/9ylRHRWRQqfGFx1wGd3aQ0njYCyS78goaOfNBeOANe2swZ4vJasudvY+U5IX79cr1Iv9QSOxiSEYhkrs4S1AvHM6SxubneFpIMe+5Q3NZSELaVgan9sORmNCLf3IhxozMYo9qM+QANBC4C9UoevZe/5MfJ04/os7QAlQuQZ3LWl9VJppbSnhUXGp3Z8opj6e00MEUiDVOLiuPbYasWzJaG2NOoJGCiL+UWe5F97HbKySDiA0WjhdRB3m73UQoaoajQMJd1hrnLgl3sIlNIvKNEqoeOhiJHX+bVRVgiXOG7sq0o8BLVeSTboTAuVLUbepd1sgTTrLnrKS0gsW1AGB+Y+WYdBLedFtZeDNku+C+b3DkKZcyqlbvD64KF0Jk69dJ2NVQAqv9yOjqHMzIRmj0RyoLj1PYB4LCmAmmYUrUm1KJIIu43lqEWPXL2KYKrNygik1saFYfMDOiBqWYWjKAo6DPE7F8evqRNQ6q98VCTKP7xpRO1EFFpqfKqacSaxQkgzXqPL2/qjUgV/LS7C/EIryJXItiQ4ZUzU6HKtBuIeMsWLJX0FcEAL06v1Mhyn3tjWCRhZbjFxnLTsRWZgYw0KnOYkKjM+AIrbxrDNHCiiNTeiC0dMnCMDg9dmU1vDbqoximELrztmUMBvGF0A57V8TzQCw==

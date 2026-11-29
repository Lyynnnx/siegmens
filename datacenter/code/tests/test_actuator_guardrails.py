from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter


class TestActuatorGuardrails:

    def setup_method(self):
        self.dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        self.controller = SensorController(self.dc)

        # Register only the sensors used by guardrails.
        self.controller.register_sensor("rack1-top-proximity", "proximity", "http://sensor1:5000")
        self.controller.register_sensor("rack1-bottom-proximity", "proximity", "http://sensor2:5000")

    def test_gas_pump_blocked_when_human_present(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)

        result = self.controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "blocked"
        assert "human detected" in result["reason"]

    def test_gas_pump_requires_alarm(self):
        self.controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        result = self.controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "blocked"
        assert "alarm must be enabled" in result["reason"]

    def test_gas_pump_allowed_with_alarm_and_no_humans(self):
        self.controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-evac_light", 1.0)
        self.controller.command_actuator("rack1-door_lock", 0.0)

        result = self.controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "applied"
        assert result["value"] == 1.0

    def test_gas_pump_requires_escape_lighting(self):
        self.controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)

        result = self.controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "blocked"
        assert "escape route lighting" in result["reason"]

    def test_gas_pump_blocked_while_exhaust_fan_runs(self):
        self.controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-evac_light", 1.0)
        self.controller.command_actuator("rack1-exhaust_fan", 1.0)

        result = self.controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "blocked"
        assert "exhaust fan" in result["reason"]

    def test_exhaust_fan_blocked_while_gas_pump_discharging(self):
        # GR-13: the symmetric case to GR-05 above -- exhaust_fan must not be
        # switched on *after* gas_pump is already discharging either, or it
        # vents the agent out mid-discharge just the same.
        self.controller.apply_causal_update("rack1-top-proximity", 0.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-evac_light", 1.0)
        self.controller.command_actuator("rack1-gas_pump", 1.0)

        result = self.controller.command_actuator("rack1-exhaust_fan", 1.0)
        assert result["status"] == "blocked"
        assert "gas pump is discharging" in result["reason"]

    def test_sprinkler_requires_de_energised_rack(self):
        blocked = self.controller.command_actuator("rack1-sprinkler", 1.0)
        assert blocked["status"] == "blocked"
        assert "de-energised" in blocked["reason"]

        self.controller.command_actuator("rack1-power_breaker", 1.0)
        allowed = self.controller.command_actuator("rack1-sprinkler", 1.0)
        assert allowed["status"] == "applied"

    def test_hvac_blocked_when_smoke_present(self):
        self.controller.apply_causal_update("rack1-top-smoke", 60.0, push=False)

        result = self.controller.command_actuator("rack1-hvac", 1.0)
        assert result["status"] == "blocked"
        assert "recirculation" in result["reason"]

    def test_power_breaker_blocked_without_escape_lighting(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)

        result = self.controller.command_actuator("rack1-power_breaker", 1.0)
        assert result["status"] == "blocked"
        assert "escape route lighting" in result["reason"]

    def test_alarm_cannot_be_disabled_during_hazard_with_occupants(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        self.controller.apply_causal_update("rack1-top-temperature", 300.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)

        result = self.controller.command_actuator("rack1-alarm", 0.0)
        assert result["status"] == "blocked"

    def test_actuator_merkle_proof(self):
        self.controller.command_actuator("rack1-alarm", 1.0)
        proof = self.controller.get_merkle_proof("rack1-alarm")

        assert "error" not in proof
        assert proof["verified"] is True

    def test_dashboard_state_contains_guardrail_events(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-gas_pump", 1.0)

        snapshot = self.controller.dashboard_state()
        assert "actuators" in snapshot
        assert "guardrail_events" in snapshot
        assert len(snapshot["guardrail_events"]) >= 1


class TestGuardrailToggle:
    """Verify the controller behavior for each guardrail setting."""

    def _build_controller(self, enabled: str | None) -> SensorController:
        import os

        previous = os.environ.get("SIMULATION_GUARDRAILS_ENABLED")
        if enabled is None:
            os.environ.pop("SIMULATION_GUARDRAILS_ENABLED", None)
        else:
            os.environ["SIMULATION_GUARDRAILS_ENABLED"] = enabled
        try:
            dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
            controller = SensorController(dc)
        finally:
            if previous is None:
                os.environ.pop("SIMULATION_GUARDRAILS_ENABLED", None)
            else:
                os.environ["SIMULATION_GUARDRAILS_ENABLED"] = previous
        controller.register_sensor("rack1-top-proximity", "proximity", "http://sensor1:5000")
        controller.register_sensor("rack1-bottom-proximity", "proximity", "http://sensor2:5000")
        return controller

    def test_default_keeps_guardrails_enforced(self):
        controller = self._build_controller(None)
        assert controller.capabilities()["guardrails_enabled"] is True

        controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        controller.command_actuator("rack1-alarm", 1.0)
        result = controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "blocked"

    def test_disabling_guardrails_lets_an_unsafe_command_through(self):
        controller = self._build_controller("0")
        assert controller.capabilities()["guardrails_enabled"] is False
        assert controller.dashboard_state()["guardrails_enabled"] is False
        assert controller.simulation_state()["guardrails_enabled"] is False

        # Human present and none of the usual prerequisites met: with the
        # floor enabled this would be blocked (see test_default above).
        controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        result = controller.command_actuator("rack1-gas_pump", 1.0)
        assert result["status"] == "applied"

    def test_disabled_guardrails_still_reject_an_unknown_actuator(self):
        controller = self._build_controller("0")
        result = controller.command_actuator("rack1-not_a_real_actuator", 1.0)
        assert result == {"error": "Actuator rack1-not_a_real_actuator not found"}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=6c3c28a75ef096c79cdb10baf7638deb4616388e0b91ae650096a3cd36b31309953b8e7ef9a9ff70e259dceb524cbc46b4763aca0ae15912885200adc3844d4a sig=rwDDcIfEl4gYkJWgIUZ4PbQMWrk1ObRxwcBci5MM3Y2edu3cRWaSkgDYesma9XoIsNlK75/ILvDgw84HU9nqZVcX2ODWIS98rOsDj7fc+xe4IVb3RD9g6+vtsNUB9YHabzvbCNTkpZsTGu9w0Mk9lj2hPVMYIs6+Y3MXo7gnepZOvjoRXai45fALdt6o/t05wALOP3XFAlWp1PaNsI7Y7nbOw5m2EPfLOxiiVCOEUFow14jerOreuksMiP3V4BSjTC944loLIPfHsDSKyPFfrawssm+0CPnHt/Ri1yBL1ZYhxWFzEb1EU/HUTOO4jLwhtqDwXFXPNGZH9WMR1nXY58SrLA6sWqGR7jTcZiSOi8P00HfWLQsexfudph7nfXVS/CVInqilxR1z9GONV8FKgsU3I4HUBvl8HLwEed2SeZ2zgsIVdgKXR1Zncu26w6EI0Sz7VTZsR/LSEbuYoPA1KdZuDD3Ju/KIYm+XpzHm0AxiHxYxSAAlxixxKDZJTmrBBnyyEFhfBo0HhmwimyyxvlY83ROSICt4Tf5A4+6/t4yKnS4hQHNwEisjRhadfZVnY1r6Yc2ZHGfjmRonwfGwY8U9VVClGCLtyIicrlDw6CEUh6tx7Px8C8XUNVnq/z7ZNrTNBMC7kRtBmZ4TOb5gm4zcp3/XxO2C6XfQwJjdAHQEjeq/EO5kIGtrf6a/KZdcG5tPZ6Kz0uHqG7HmXltAU4x4hjLQY9bLXBEfQOEw3a/gVz/Mt5HHt+Kzctv4Yq4AauLC2HoLv0iTjNqUtHx/bWAcKh46UJvO+3kYWBiE/CUE7Oqe1Vkam8ezkNVBbMO8H+L43m+4sZ1cESVuBl3PfI37JTwVINTXRbYApzhoTqJqgJoRMFcikTOVlxe6IXB73fm46bIOH8/moQrG8iNbEDQOKSk6aOFd9i4rARAwSMqgi9aPwvJKtW8xfXTUIkVAVVEZXJx9yyKPl0K3vdR9yq1ufy/D+gXnEzZqhez1MoADPNUJFvgQq0YggJiS2aTpMCvGwxQFrx3vJgpc44pRcaLOVradt5mOsj5DGr/CRgcu2NcftmLusmjmdgF33ptKCYW1t/bcVmaf2ZHXXFjEZIZ1YkqV3SZ7Bnm3I9nT+SkYuG49sgMJ/LDKtAGJKg3IjL6JP6sUHbseOfI3peyHA7gJ8q66Onl686j6FJ6C4+8Xbyw94J+0IijOfNF4b9NAKddq8T8y9cbTdeLqRPot5b8O5rnOaix9SFsNzWvqQwgnrtvTEqUIiECCPGFqmQKi/7SeOt6rf6lJA5C6fjWZiyqOiNWxHm6q5O+CsYKlXPhEOlHt6Y6a51XzjtfUbXMte9LMPB7QkG8sXQa+WzhUbw==

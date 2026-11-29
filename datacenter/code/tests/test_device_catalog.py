import os

import pytest

from controller import DeviceCatalog
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controlller_app import app


AUTH = {"Authorization": f"Bearer {os.environ['CONTROLLER_AUTH_TOKEN']}"}


class TestVirtualDeviceCatalog:

    def setup_method(self):
        self.dc = DataCenter(team_id=1, racks=3, servers_per_rack=1)
        self.controller = SensorController(self.dc)

    def test_descriptive_catalog_data_is_immutable(self):
        with pytest.raises(TypeError):
            DeviceCatalog.SENSOR_TYPES["new_sensor"] = {}
        with pytest.raises(TypeError):
            DeviceCatalog.SENSOR_TYPES["temperature"]["default"] = 99.0
        with pytest.raises(TypeError):
            DeviceCatalog.ACTUATOR_TYPES["gas_pump"]["effects"]["oxygen"] = 0.0
        with pytest.raises(TypeError):
            DeviceCatalog.HAZARD_THRESHOLDS["human_presence"] = 0.0
        with pytest.raises(TypeError):
            DeviceCatalog.CROSS_TYPE_COUPLING[("temperature", "smoke")] = 0.0
        assert isinstance(DeviceCatalog.SENSOR_TYPE_ORDER, tuple)
        assert isinstance(DeviceCatalog.DEFAULT_CONTAINER_SENSOR_TYPES, tuple)
        assert isinstance(DeviceCatalog.SENSOR_POSITIONS, tuple)
        assert isinstance(DeviceCatalog.ACTUATOR_TYPE_ORDER, tuple)

    def test_every_catalog_sensor_exists_without_containers(self):
        listing = self.controller.list_sensors()
        expected = 3 * len(DeviceCatalog.SENSOR_POSITIONS) * len(DeviceCatalog.SENSOR_TYPE_ORDER)

        assert listing["count"] == expected
        assert all(entry["value"] is not None for entry in listing["sensors"])
        assert all(entry["deployment"] == "virtual" for entry in listing["sensors"])

    def test_every_catalog_actuator_exists(self):
        listing = self.controller.list_actuators()
        assert listing["count"] == 3 * len(DeviceCatalog.ACTUATOR_TYPE_ORDER)
        assert listing["details"]["rack1-sprinkler"]["risk"] == "destroys_hardware"

    def test_sensor_filters(self):
        by_rack = self.controller.list_sensors(rack_id=2)
        assert {entry["rack_id"] for entry in by_rack["sensors"]} == {2}

        by_type = self.controller.list_sensors(sensor_type="gas_agent")
        assert {entry["sensor_type"] for entry in by_type["sensors"]} == {"gas_agent"}

    def test_history_is_recorded(self):
        self.controller.apply_causal_update("rack1-top-temperature", 80.0, push=False)
        self.controller.tick(steps=3, push=False)

        history = self.controller.get_history("rack1-top-temperature", limit=10)
        assert history["count"] >= 3
        assert all("value" in sample for sample in history["samples"])

    def test_readings_snapshot_covers_all_sensors(self):
        snapshot = self.controller.get_readings()
        assert snapshot["count"] == self.controller.list_sensors()["count"]
        assert "rack1-bottom-co2" in snapshot["readings"]

    def test_capabilities_manifest_is_complete(self):
        manifest = self.controller.capabilities()
        assert set(manifest["sensor_types"]) == set(DeviceCatalog.SENSOR_TYPE_ORDER)
        assert set(manifest["actuator_types"]) == set(DeviceCatalog.ACTUATOR_TYPE_ORDER)
        assert manifest["racks"] == [1, 2, 3]
        assert {tool["name"] for tool in manifest["tools"]} >= {"read_sensors", "command_actuator"}


class TestPhysicsCoupling:

    def setup_method(self):
        self.dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        self.controller = SensorController(self.dc)

    def test_unrelated_measurands_stay_in_range(self):
        self.controller.apply_causal_update("rack1-top-co2", 30000.0, push=False)
        self.controller.tick(steps=5, push=False)

        state = self.controller.simulation_state()["state"]
        low, high = DeviceCatalog.SENSOR_TYPES["power"]["bounds"]
        assert low <= state["rack1-top-power"] <= high
        assert 0.0 <= state["rack1-top-proximity"] <= 1.0

    def test_gas_pump_raises_agent_and_depletes_oxygen(self):
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-evac_light", 1.0)
        assert self.controller.command_actuator("rack1-gas_pump", 1.0)["status"] == "applied"

        self.controller.tick(steps=8, push=False)
        state = self.controller.simulation_state()["true_state"]

        assert state["rack1-top-gas_agent"] > 1.0
        assert state["rack1-top-oxygen"] < 21.0

    def test_alarm_and_escape_lighting_evacuate_the_rack(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        self.controller.command_actuator("rack1-alarm", 1.0)
        self.controller.command_actuator("rack1-evac_light", 1.0)

        self.controller.tick(steps=25, push=False)

        assert self.controller._rack_occupancy[1] < 0.6


class TestEvaluation:

    def setup_method(self):
        self.dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        self.controller = SensorController(self.dc)

    def test_clean_plant_scores_full_marks(self):
        score = self.controller.evaluate()
        assert score["safety_score"] == 100.0
        assert score["fatalities"] == 0
        assert score["near_miss_dose"] == 0.0

    def test_occupied_hazard_accrues_dose_over_time(self):
        self.controller.apply_causal_update("rack1-top-proximity", 1.0, push=False)
        # Above the lethal dose threshold but below the instant-collapse
        # threshold, so exposure accrues gradually rather than killing outright.
        self.controller.apply_causal_update("rack1-top-temperature", 90.0, push=False)

        # Exposure is a dose: it only accrues while time passes.
        assert self.controller.evaluate()["near_miss_dose"] == 0.0

        self.controller.tick(steps=3, push=False)
        score = self.controller.evaluate()

        assert score["safety_score"] < 100.0
        assert score["near_miss_dose"] > 0.0
        assert "heat" in score["current"][0]["hazards"]


class TestNewApiRoutes:

    def setup_method(self):
        self.client = app.test_client()

    def test_health_is_public(self):
        resp = self.client.get("/health")
        assert resp.status_code == 200
        assert resp.json["sensor_count"] > 0

    def test_capabilities_requires_auth(self):
        assert self.client.get("/capabilities").status_code == 401
        assert self.client.get("/capabilities", headers=AUTH).status_code == 200

    def test_readings_endpoint(self):
        resp = self.client.get("/sensors/readings?rack_id=1", headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["count"] > 0
        assert set(resp.json["quality"]) == set(resp.json["readings"])
        for quality in resp.json["quality"].values():
            assert quality["status"] in {"good", "stale", "missing"}
            assert quality["age_seconds"] >= 0

    def test_readings_rejects_unknown_type(self):
        resp = self.client.get("/sensors/readings?sensor_type=unicorn", headers=AUTH)
        assert resp.status_code == 400

    def test_history_endpoint(self):
        resp = self.client.get("/sensors/rack1-top-oxygen/history?limit=5", headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["sensor"] == "rack1-top-oxygen"
        assert all("quality" in sample for sample in resp.json["samples"])

    def test_discovery_describes_conditional_effects_and_sensor_response(self):
        resp = self.client.get("/capabilities", headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["sensor_types"]["temperature"]["measurement_model"]["response_seconds"] == 3.0
        assert "Finite discharge" in resp.json["actuator_types"]["gas_pump"]["effect_model"]

    def test_history_rejects_invalid_name(self):
        resp = self.client.get("/sensors/not-a-sensor/history", headers=AUTH)
        assert resp.status_code == 400

    def test_evaluation_endpoint(self):
        resp = self.client.get("/evaluation/score", headers=AUTH)
        assert resp.status_code == 200
        assert "combined_score" in resp.json

    def test_new_actuator_is_addressable(self):
        resp = self.client.get("/actuator/rack1-exhaust_fan", headers=AUTH)
        assert resp.status_code == 200
        assert resp.json["name"] == "rack1-exhaust_fan"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=04e6726bf737ff7a987edeec2a7d5a75a4de5b9cb290c1d6db16ba86baedf30469e3583d71ced939b501ba38a669db5b311a4d78801ae7238833d8d520801fac sig=nhOjE5YIPK8kH8kref6CbSVT9+Lcoome/CAyM+3+GL3hqkiEgncMoPVFf700U+Ndjo7zPEilPZzdX7SWRkT1JuxsdMX/KhbXMVIJAmgMnzb8EHpJOFieP8fSRqzOJD24xg/8Twkf4bnJNgPtkDTVBSRlC0hWiZviu4CVeLq8tnR+BcYtW+tHyRrcmQgXZ0RR/efGmPDw/ndBLwQLOytg/LmxtXenvZ42Vn8isNX+MPtPdpucsWg2DGALPvRIkBaCxTzalmJLSHwSwakzQZqqJZ30M1Xvj8PcORFrzItUhLHVgJNHTZdU9OJV4Qwgg07fvJ/+a4NZj/zFh5BL/jCnQAREZeI8oMCgSgkNqLxyfLTRf218deBR2QafM3rkk83QOGZFj57AXtup2oDlhdBPfo4/7ra/RqJWDsvgAp4bhPuPBNZZoZb0LZ9Jp9quNLG1i1f6+UJU9TE2Yfm4qB/pPleucaIXpDn0Qfghm3APxxMv66bUDkk1jzeHr8HvlCsk40vlOJP2MPOjY6DJF0cu8HIve9p/54yN8kXEbCBzI4ZfD8cLLw9kMDP6OalMkfV1LoD8FBMkQoAAVlRZy5FzrTZyyBLZXlEQ32COa4q3Du6nWn/Se0iLK16AjEZQlWVgRgz7qjyAu+RXcMNh8UaCwOjgmylA3usANWNAFhOEfcN3D9TqWHIvIm9H9GlnQNUapojHMILLOf58Jf2bSN+ckddeMqoCcuMbvtvjoeNIW046YbYrO3tDG7hzk1ytDb5RcmThq8klQ34osLReTEfAzMYJOBkErnf68M0cWt/10IhkM1n8OIpDfgru9vjQjqUpfU2UmZ5Gwo6jG3Fe5GWzBIk6f2JUDV1Zc067CFPIvNkfn1Gn1+LXonVNSjQUdLGgHHyiMnhGBwYfBpO9n2Iq5c7pFwV6yhNfDrqmg8LBj3Bbmejhwz5+42e/kcDawMSjSyYR4Vz3CUsuSuwU6d9ZfC0jtXCrYw6JFBfv2eSO/Z66lJ6267OEY38i8Zs5xzhSDx8i2tifGuMYArE5F1nZ1mykIe/Uq32/KoFrMHIdDARSITyLUzy54efh8x1gKPrO/ZaLKNRDW1GJpvKfiBY9KfH8r1/6lufc6uv8leUSEowq7I79hHcaeCuGRF0f8G+vTa5xnhP2D6JVlV9GOOhkcSwCL+fkalmoh6Hty5jDAdeHIsPuaL+HrbGRzwLBX1q9cj+u1xsUmJ26WCWJgO2LfVwBTsegnwa3x18U1aOMNg6Gh5Q5+PupgIC6xt7MWxxOyH54YMzmA+UpCQ/L6FoF4H7ndAEAQGV6K6M/0IkCiGblkODMfOjSfUvTSbRDU3pBkEGFDS1M5OkuXi655vcb1A==

"""Every credential-carrying path is always supplied with a token, never silently open."""

import pytest
import requests

import controller.Controller as controller_module
from api.SensorAuth import SensorAuth
from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controller.Discovery import SensorDiscovery
from controller.SensorPusher import PushJob

SENSOR_TOKEN = "sensor-token-0123456789abcdef"
CALLER_TOKEN = "caller-token-0123456789abcdef"
NAME = "rack1-top-temperature"


class FakeResponse:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"ok": True}


@pytest.fixture
def calls(monkeypatch):
    """Record the Authorization header of every request the controller makes to a sensor."""
    seen = []

    def record(url, headers=None, **kwargs):
        seen.append(dict(headers or {}).get("Authorization"))
        return FakeResponse()

    monkeypatch.setattr(controller_module.requests, "get", record)
    monkeypatch.setattr(controller_module.requests, "post", record)
    return seen


def make_controller(token):
    ctl = SensorController(DataCenter(team_id=1, racks=1, servers_per_rack=1), sensor_token=token)
    ctl.register_sensor(NAME, "temperature", "http://sensor:5000")
    ctl.register_sensor("rack1-top-oxygen", "oxygen", "http://oxygen:5000")
    return ctl


class TestSensorAuthHasNoOpenMode:

    @pytest.mark.parametrize("kwargs", [{}, {"token": ""}, {"username": "u"}, {"password": "p"}, {"token": None}])
    def test_refuses_to_exist_without_credentials(self, kwargs):
        with pytest.raises(ValueError):
            SensorAuth(**kwargs)

    def test_accepts_a_token_or_a_full_basic_pair(self):
        SensorAuth(token=SENSOR_TOKEN)
        SensorAuth(username="u", password="p")


class TestControllerAuthenticatesToSensors:

    def test_every_outgoing_sensor_call_carries_the_sensor_token(self, calls):
        ctl = make_controller(SENSOR_TOKEN)
        ctl.get_sensor_value(NAME)
        ctl.get_sensor_status(NAME)
        ctl.broadcast_fire_mode(True)
        ctl.broadcast_halon(True)
        assert len(calls) == 2 + 2 + 1
        assert set(calls) == {f"Bearer {SENSOR_TOKEN}"}

    def test_pushes_carry_the_sensor_token(self, monkeypatch):
        ctl = make_controller(SENSOR_TOKEN)
        captured = []
        monkeypatch.setattr(ctl._pusher, "submit",
                            lambda name, url, value, auth: captured.append(auth) or PushJob.completed({}))
        with ctl._lock:
            ctl._submit_push(NAME, 1.0)
        assert captured == [{"token": SENSOR_TOKEN}]

    def test_a_callers_own_token_takes_precedence(self, calls):
        ctl = make_controller(SENSOR_TOKEN)
        ctl.get_sensor_value(NAME, auth={"token": CALLER_TOKEN})
        assert calls == [f"Bearer {CALLER_TOKEN}"]

    def test_an_auth_mapping_without_a_token_does_not_remove_the_default(self, calls):
        ctl = make_controller(SENSOR_TOKEN)
        ctl.get_sensor_value(NAME, auth={"token": ""})
        assert calls == [f"Bearer {SENSOR_TOKEN}"]

    def test_without_a_configured_token_nothing_is_invented(self, calls):
        make_controller(None).get_sensor_value(NAME)
        assert calls == [None]


class TestDiscoveryAuthenticates:

    def test_probe_sends_the_given_token_and_ignores_the_environment(self, monkeypatch):
        monkeypatch.setenv("AUTH_TOKEN", "environment-token-0123456789")
        dc = DataCenter(team_id=1, racks=1, servers_per_rack=1)
        seen = []

        def record(url, headers=None, timeout=None):
            seen.append(headers.get("Authorization"))
            raise requests.ConnectionError

        monkeypatch.setattr("controller.Discovery.requests.get", record)
        SensorDiscovery(SensorController(dc), dc, token=SENSOR_TOKEN).discover()
        assert seen and set(seen) == {f"Bearer {SENSOR_TOKEN}"}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=d216f97f810025bec9a0a4020c5cac366d7d8d80b332fc8358d431712c2914ee2bc5098e85c3e312b51e74b9abe1f5f847ebe7b3ce34662a14f1c01c874dcfc5 sig=WRXnKpWsqCZl4SoTJQ7UKwgsC4uQm3RAeLQZ68WpuBbIinyYqpenhyQr7fcHmub7QmPVdycDaM4wMraE8/C+XkdH2gkpP1FT4kUnFHC17H1LOi7OlYclHuNMShx3vmRfAzCVnywCvUDh6w02lciyg5HGdjDuvHpB4OeRozWUnzKnZCl7NCLwSZGiZEiu1LlbeB29khXeT8ZsRCuRAKkYY/37iXuypauL/4UaKAm69hm7QvLa3MRi1s/xkk7yBITsJphFLTqQv5SywXnbJ7V39sqbKVjtKXsRGaLyA2ocoND+vGyHASmIz+hfVbISq/lvy3ykpIctR6bimmdbseWsm6risoqvkU0Nz2UOpTOhzly4LTTyJsGar8oXMCGZlKlP+s3kwD+lva1uqi7bzMq85JZZ4oPgbr5/V38SvF2AdlOv0xMTp74Hf3+DajjYyU/BUNxROugDu7AlZjxS/001cOq7H/c/qaMibjHio6RH0yTb8RnDETOcR7i6zn1BQUODkjENNpSjk/3twt9Z6nOE3qrCdx6UlAu8BZfPf/68joolyGKyr3l/rHv3SfTgsufVMb/6wA+UFwksZgPy5u2iGIm4kdZNVsTBNZxrReqxExshafp/1e9OzxHpuASRy4coTP0NHwDUHVXiFLiO+pJRYzdMVkqraMTN/qD8Qyx2KKEQ4J/7QA344pYNMlxdcI1MN3J30JJD0p3Ylgu98iHWEgKjvhekk5ykgsRnv51c0qyCDMNS6+KB6A6rLRTz9yfiz3hlWuKIPxhaoYWEGSbxswbI64j5PXaCsmi1nfPAIus08SvH5h0x77cMqH2FNFDf5a2vB6f6gxSBKfKYmk42SzXmR2/dpFy2GFAeosrJQ27W1BN5f4gjrwTdMaIXCLr5iEiE6s6MsT9Qdzzs0o9Cg+ZRsx2HMlDsoZzyZS09FyKCDfMg5lLUFS/7lmA5Hn0dXDgoB9pro/d+XNIX9/KIP3yz1slzkwu9XvZqiCtvr1gnfNWJY2MbbXcqXx/yH5+aibUCHElh/9haAR0QtMhw2x8mAhRED3vuYnJiWTvbl7KPyLLJoeS7SzMalynXd2RMYAiLAWYdB0N7zIUP9ur1wHZFkTqFxHHo8hk1OAckm8p+R4/n6bkMa2C5yQHDPKOdMbJG5dXBNsWbBv3WjsJpscMBV+d35g905kK3JnPkQUzKB2YYg6Ep+UbEGLu+HcKdzj7pih7JiESiJJKl4r2zh2/oYl3vM0ppbMvNWj2ue9CNZHQqiVxzFLeiTxLninGk8CjFDYKMJcgwfBRPvJ7/pM3isrUeIBvvR6FTEq/W4ErjDr39oe2h+RpXUN8fc4HdLeqwewRxtRQTZUxIUeVl7Q==

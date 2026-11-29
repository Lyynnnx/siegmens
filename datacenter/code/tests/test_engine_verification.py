"""Checkpoint 2.1: the direct-engine verification harness must stay green in CI."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_engine import run_checks


@pytest.fixture(scope="module")
def results():
    return run_checks()


def test_harness_produces_checks(results):
    assert len(results) > 50


def test_no_check_fails(results):
    failures = [f"{r.group}::{r.name} {r.detail}" for r in results if r.status == "fail"]
    assert not failures, "engine verification failures:\n" + "\n".join(failures)


def test_every_actuator_is_exercised(results):
    from controller import DeviceCatalog

    exercised = {
        r.name.split(":")[0]
        for r in results
        if r.group == "actuator" and ":" in r.name
    }
    assert set(DeviceCatalog.ACTUATOR_TYPE_ORDER) <= exercised


def test_causality_checks_are_actually_observed(results):
    """Guards against the harness silently degrading into all-skips."""
    causality = [r for r in results if r.group == "causality"]
    observed = [r for r in causality if r.status == "pass"]
    assert len(observed) >= 0.9 * len(causality)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=16cbe7fcfc2e2487121b88d1a8d22c1865a6cd479bf567e478d45b1af35390e8ea9966c2e91e4794b7df867af1179331275553dc133d23e002a3e10b0298bdc4 sig=aBAbBMBOXQKilZzQpJRXIwkMRuOyHTsMVbjjzzjRaA65dvEznSyoyxelbiatsJ3gVwBZ9yRF2Cb0kip+jWNt7rmmVTQ9io1sNrBeR+a6QZV8kH9cCyZklVdZ/oIicu+buCIhaJMpIEbigxlCXQmGhXg07fe4KoyTr0ogF43dLSw1DyRod1pX+B6xbu02tr1e3UvSjuQn89CqXevqkQkakITblzintqjqr/S7O4OceXJRWXu+5AFAV3g7fDmE5jyyWs0WJiLd2MgnN90RInvOA5iM66LuScSr71FHf7Jje3iwxiUz4c3RXxP5JuxWJTOq0eRpXCKi0FMQvJZ6xyvoC8KyUV5HxtoERs//7g02q7KuXoR6emTbZaIb+5NrgFu+I3MLdwh7TsIEHcVSQSuHADdYwXBoExxwwhKfqyA7GcyBlNiJRheru0JSy5JLh62ewdSNLBm5a5FNvxJpjtjuHXeVn9WP3V5G1g+rk127KMWAkVaOIegx5hK3pnp/7+CR3qwYrQs/3LptSPuEX1LznNRKukFMrkF9caGje7sialeNId12/A+9gUA4b5CrkE3fPbawfxvHwZTz4eoObBAgsC/6UWv4AUBGqL5b9CZLVTD/uc0Jeevdn4WzLc/DyKUSVoO6Si7WonbSfmGeviVa20qhMi2eWHaWdymgfh77v+6sfp4lVWVthg41kHRzqJGgxER1A3sgCSmCsm7zbIi5YLKoTIaw4iYPqd68OEQoj8EVk8Juwq/GZqO6KRtSKwdGH974jLgUO7db3iCFc9UIaLZMXLf/yqEjm7dEpENgukfALE/9bp4zGFuSaXFhbs6gY7ANtnsSLxsj9ujJzJDNSYAG+QhQar9I1oq8fC3TR/SN9uEM82IDhxoUjg5EK9kCQekP4cCW4LULXMlMAw+HTw2t18EMbYGjzcfR3Ixr/fI+5jHNpUHRgXEo213TYApDDpahkYP90CBZTGtNKzeBtaqZmqa+pNSNU573M7xSN77ue1Tbq98xNA6q9vdj7TDbcRg3O08F9FwY7AFcCL6qfPcqrBKnCXqvcKVx+fdM5pdK4Rh1jphEXF52+rGb6qwUq9ag1hEzrTyrDayEBbo3QUeAbyvveTdPArgHUR3xg68ah4bIrrwYImcOSWOCLLMhdR8Y8XwhQEbrxgXavTsIC05kNK9xz3MhzG92FRua50WpQljgRryiC9geYcnihEgEJHTN57nzReScV5w77gZSw/JAfcunf76nJL/+gmoAkVJ86erUo4mgt1GFmj1UeQAauwE75NvRIRpikXWV5v1Jae84Qu3x0z8GAd8UNJk6jODLeYiFjHFARrMGWhzBNufOkhhidk/Y6nBsZ1hscGdVyQ==

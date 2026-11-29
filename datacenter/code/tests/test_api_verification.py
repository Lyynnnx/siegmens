"""Checkpoint 3.1: the API harness boots a real HTTP server and must stay green."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_api import run_checks


@pytest.fixture(scope="module")
def results():
    return run_checks()


def test_harness_produces_checks(results):
    assert len(results) > 40


def test_no_check_fails(results):
    failures = [f"{r.group}::{r.name} {r.detail}" for r in results if r.status == "fail"]
    assert not failures, "API verification failures:\n" + "\n".join(failures)


def test_all_checkpoint_groups_are_covered(results):
    expected = {"reachability", "sensor_read", "test1_command", "test2_guardrail", "test3_logging"}
    assert expected <= {r.group for r in results}


def test_guardrail_and_logging_checks_are_substantive(results):
    """Guards against the harness degrading into skips on a remote target."""
    for group in ("test1_command", "test2_guardrail"):
        observed = [r for r in results if r.group == group and r.status == "pass"]
        assert len(observed) >= 5, f"{group} lost coverage"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=b6dc8ae598694cb5d4237c5d8fd4e9a001f5b9fa7c38b6724922faa8928bf73388d2346875461b05086eb7c1ed44ff5d69601e41d81947644e74402e8e6a0183 sig=gRaFOxTRPY/slakzyqissvYHCHuQb7+5kzQmm4xF9+ARA7EnEf3m0Q7JPwJGdH7TmwPpBu/+miuZtVypBNMWFlQ8mA2pVYR/8NrmTghIiD7YoFzQlP0Tr+zZl8CXxClhSKCA2B48tuHYzUVK9OhcIa8qcKFEiD+ho+l5EkSxC9220G1PxQ7zBRVnvaY3zxLjrlBAD8zCgFNXpKCsyblVaG6Y/ZMlb7nLre0xbhh+fQm1XWKthMThi+9zOE3imJfA8Gewtvy/gz+USx95rUNv+x2GBHLnwfGPgrbZm4tU+FAgun/z4FfMXwwhxrLYNO8qEMIFyGHD6lMyex8FPFv4VBGd5c2R9z82FTRAb8AipxpdN4LYk1GSKd2bGYKDvVjki0zev8zB8gtP7xF1hT/DLZS71vaXkKjW8FEPwyLotOeO2Kxq9r5zEinOJF5Hb6WGBMJu8l7PQvzomXzjMCgdPTIIUWcr7frq07CX/mAUVlBotSI+5WHfw8HK7YqcFWlKiLTv0/u8aM8WiYQzIeD/u/3yxXSJpNKQaIDJb6H9rtzJeQdHwUtvow4+V4Y8l6/rxTUWaGkQR0C3DNKu65mO7X+EmyMTZpNF8tg1HM/2/DxQFIMj/tUZvd3ZPyBc2KPaGn+F9SAKw1sAF9ZKQy0qhJcymG1/ILgDv8rwFtk3gGcN5V6aE522jpM08yacs02S/RniWjLzB6dT5XazTHuWa0ibElAvmLgTsUpUnZfYlhTpFHLQ0fOWz/Cnd5ERVaz2SEQ+SlkRVtoiSZ3eLlSPN/MlcO7CelS3uohLnZp4dQuARAZu5d/k9R73JwBIvK0UqDjERe1ICZG6/fnCn20JgS9aG1wpwuc5raSpgZLmEMbZ9Z8al34Zm2MvXWbmyoyto5tek9scvK7GRPFF4NYJ/oD5hbPkZ1XsBD3sCK/NJsoAbbKTt7tw53TIQg+G/7jMoqCfpjZjhA5NlFl/bkGwIxv7AadgsrRqH0QyJiK6EMKz+JKRmAJo8LXa4FcMsR6YhhByXg5l3iBp0FmhhZTHhSauvWgtZXBIQL0Nd73Uqg5vFY5OgGd1RPwT0kMgMu3H707erp+wnk2aU4XEKWIPw597hSrf0jYbS83aK+8b1TC3bFggRjHnVXdph2jEFf/j+0SyRpGvpkGldBTunzKvMl/BQetcfeIzMi9N1yd6GeYlHdSDp080BWWZ6LQ71U0FhH6Lm4p8hEzM4e/W/iLJmSVK8Zj+DhyLipvCv1IjEQtEgdlxWF6EjxK3u+8o8lNweg8+hr3Qw0o0m9x+Q7a6B2p5+7ExyV55O7xaowAvCa/mXRbr3uweBCLZF9q2MdzptWNtFN1K9eaHFhsZb5ucJg==

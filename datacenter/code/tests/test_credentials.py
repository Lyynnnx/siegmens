"""Credentials: no built-in defaults, strict loading, and fail-closed start-up."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from api.credentials import MIN_TOKEN_LENGTH, CredentialError, load_token, tokens_match, validate_token

CODE_DIR = Path(__file__).resolve().parents[1]
STRONG = "Zr8w-kQ3mT_vN6pLx0aYd9HcB2eUfJ4s"


class TestLoadToken:

    def test_reads_inline_value_and_strips_whitespace(self):
        assert load_token("T", {"T": f"  {STRONG}\n"}) == STRONG

    def test_reads_value_from_file(self, tmp_path):
        path = tmp_path / "token"
        path.write_text(STRONG + "\n", encoding="utf-8")
        assert load_token("T", {"T_FILE": str(path)}) == STRONG

    @pytest.mark.parametrize("env", [{}, {"T": ""}, {"T": "   "}, {"T_FILE": ""}])
    def test_missing_token_is_an_error_with_instructions(self, env):
        with pytest.raises(CredentialError) as caught:
            load_token("T", env)
        message = str(caught.value)
        assert "T is not set" in message and "T_FILE" in message
        assert "token_urlsafe" in message

    def test_inline_and_file_together_are_ambiguous(self, tmp_path):
        path = tmp_path / "token"
        path.write_text(STRONG, encoding="utf-8")
        with pytest.raises(CredentialError, match="not both"):
            load_token("T", {"T": STRONG, "T_FILE": str(path)})

    def test_unreadable_file_is_an_error(self, tmp_path):
        with pytest.raises(CredentialError, match="T_FILE"):
            load_token("T", {"T_FILE": str(tmp_path / "missing")})

    def test_empty_file_is_an_error(self, tmp_path):
        path = tmp_path / "token"
        path.write_text("\n", encoding="utf-8")
        with pytest.raises(CredentialError):
            load_token("T", {"T_FILE": str(path)})

    def test_reads_the_process_environment_by_default(self, monkeypatch):
        monkeypatch.setenv("CRED_TEST_TOKEN", STRONG)
        monkeypatch.delenv("CRED_TEST_TOKEN_FILE", raising=False)
        assert load_token("CRED_TEST_TOKEN") == STRONG


class TestValidateToken:

    @pytest.mark.parametrize("weak", [
        "secret", "SECRET", "password", "changeme", "change-me",
        "change-me-strong-random-token", "your-token-goes-here-123",
    ])
    def test_rejects_known_placeholders(self, weak):
        with pytest.raises(CredentialError):
            validate_token(weak)

    def test_rejects_short_tokens(self):
        with pytest.raises(CredentialError, match="too short"):
            validate_token("a1" * ((MIN_TOKEN_LENGTH - 1) // 2))

    def test_accepts_minimum_length(self):
        assert validate_token("x7" * (MIN_TOKEN_LENGTH // 2)) == "x7" * (MIN_TOKEN_LENGTH // 2)

    @pytest.mark.parametrize("bad", ["a" * 20 + " b", "a" * 20 + "\nX-Injected: 1", "a" * 20 + "\u00e4", "a\tb" * 10])
    def test_rejects_characters_that_do_not_belong_in_a_header(self, bad):
        with pytest.raises(CredentialError, match="printable ASCII"):
            validate_token(bad)

    def test_error_messages_never_contain_the_value(self):
        for value in ("Passw0rd", "short-1", "bad value " * 3):
            with pytest.raises(CredentialError) as caught:
                validate_token(value)
            assert value not in str(caught.value)

    def test_file_error_does_not_contain_the_value(self, tmp_path):
        path = tmp_path / "token"
        path.write_text("hunter2", encoding="utf-8")
        with pytest.raises(CredentialError) as caught:
            load_token("T", {"T_FILE": str(path)})
        assert "hunter2" not in str(caught.value)


class TestTokensMatch:

    def test_equal_tokens_match(self):
        assert tokens_match(STRONG, STRONG)

    @pytest.mark.parametrize("provided", ["", STRONG[:-1], STRONG + "x", STRONG.swapcase(), "\u00e4" * 5])
    def test_different_tokens_do_not_match(self, provided):
        assert not tokens_match(provided, STRONG)

    def test_an_empty_expected_token_never_matches(self):
        assert not tokens_match("", "")
        assert not tokens_match("anything", "")


def _run(code, extra_env):
    env = {k: v for k, v in os.environ.items()
           if k not in {"CONTROLLER_AUTH_TOKEN", "CONTROLLER_AUTH_TOKEN_FILE", "AUTH_TOKEN", "AUTH_TOKEN_FILE"}}
    env.update(extra_env)
    return subprocess.run([sys.executable, "-c", code], cwd=CODE_DIR, env=env,
                          capture_output=True, text=True, timeout=120)


class TestServicesFailClosed:
    """Each service must refuse to start without a usable token."""

    @pytest.mark.parametrize("module", ["controlller_app", "dashboard.dashboard_app"])
    def test_refuses_to_start_without_a_token(self, module):
        result = _run(f"import {module}", {})
        assert result.returncode != 0
        assert "CONTROLLER_AUTH_TOKEN is not set" in result.stderr

    @pytest.mark.parametrize("module", ["controlller_app", "dashboard.dashboard_app"])
    def test_refuses_the_old_default_value(self, module):
        result = _run(f"import {module}", {"CONTROLLER_AUTH_TOKEN": "secret"})
        assert result.returncode != 0
        assert "placeholder" in result.stderr
        assert "secret'" not in result.stderr.split("CredentialError")[-1]

    def test_sensor_refuses_to_start_without_a_token(self):
        result = _run("import sensor_app; sensor_app.create_app()", {
            "SENSOR_TYPE": "temperature", "SENSOR_POSITION": "top",
            "RACK_ID": "1", "TEAM_ID": "1", "SENSOR_ID": "0",
        })
        assert result.returncode != 0
        assert "AUTH_TOKEN is not set" in result.stderr

    def test_controller_starts_with_a_token_from_a_file(self, tmp_path):
        path = tmp_path / "token"
        path.write_text(STRONG, encoding="utf-8")
        code = ("import controlller_app as c; "
                f"assert c.CONTROLLER_TOKEN == {STRONG!r}; print('ok')")
        result = _run(code, {"CONTROLLER_AUTH_TOKEN_FILE": str(path)})
        assert result.returncode == 0, result.stderr
        assert "ok" in result.stdout

    def test_sensor_token_defaults_to_the_controller_token(self):
        code = "import controlller_app as c; assert c.SENSOR_TOKEN == c.CONTROLLER_TOKEN; print('ok')"
        result = _run(code, {"CONTROLLER_AUTH_TOKEN": STRONG})
        assert result.returncode == 0, result.stderr

    def test_a_separate_sensor_token_is_used_and_reaches_the_controller_and_discovery(self):
        other = STRONG[::-1]
        code = ("import controlller_app as c; "
                f"assert c.SENSOR_TOKEN == {other!r} != c.CONTROLLER_TOKEN; "
                f"assert c.controller._sensor_auth == {{'token': {other!r}}}; "
                f"assert c.discovery.token == {other!r}; print('ok')")
        result = _run(code, {"CONTROLLER_AUTH_TOKEN": STRONG, "AUTH_TOKEN": other})
        assert result.returncode == 0, result.stderr

    def test_a_weak_sensor_token_is_refused_instead_of_falling_back(self):
        result = _run("import controlller_app", {"CONTROLLER_AUTH_TOKEN": STRONG, "AUTH_TOKEN": "secret"})
        assert result.returncode != 0
        assert "AUTH_TOKEN is a well-known placeholder" in result.stderr
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=bc5d8ee8de4783927d53f1baa99d217e30ffe635b5a536edfff53928c7e2164f931ee218ea20f1262ed63edafa399a723cbc4ca5190a24144065b6d75e2eeb54 sig=oG6YIpJxASFQlToQ03gmaG09UbV/NLb+FdWCIM4p6NIKD196i4y/bAkj9VMMckEfkUTk610jAApw2xyqjqfWikM9kkvkq+xrZrw2g2e1dcnACUfJySOR3tUYXnZtukTG4bhx5fOPYW1L5CI4lPYazbofnZbhoj+4nmsM3BXTcN+D37VKp9K05a3koYKAWu7SB9Jn2u2bsHk98c/3spB2/VZBQ4f9vwDRzNgRAiHuVJZhAmVR/6FI+m13oA94wOlumfpWgqGM9FcDdhuvubdbtMZ+NSowi4FzwfXmjP81J+g5teNUG0+8+jKT4OQhcmVAuTYMWBA/bup2JN0UUBPuYtiy7Jz2W0f7Umtzj/DazHKHST5o3Zoc4lVCqNAyst4ZlbWpkIEGDFMZXlELT2Hi3MO0SPvg3Xhtp+Fl9Roq/BDNzQPndDhJoelWoKP3yrV46Kq/bZnoAIqerqW39TgY39pJjOhnUu+J087M0h4Gi5bvZdcxFgA51XCLDCaop2Jusi/CQ34HbRzEpvGyOFM7jrVFA+NBY7xXptkW3wR00/w49kiEKsn7ApEMszfgffycK5K2lUyfaA619UsNmFhzFI4AlROr3fdt1OKg20dkuzla3/R2WjwxMNtERg9r2xNEixHgAiV9HrbT2CdZ+xIaxvLRgFglsd0315xmptDqtpjhRtS7AmELZ9RQHyl8JiIAicKYtLYeUOxTEvY9ATSMpQotk0G/WFWc4yXv081/bDUZRa1TuFU6CYaEAkXhdm4xdbdGjQd+KtM90rSqido81RdqB4gYJUTk3PKcngyYAcZeyFq3aGX7ypkxG4ZJ93anEnAlpsitFLY1sah4mP5E5yv4AJxzPOijkdn7F9PNoXukF2mzztK3D/rDFx8gzkwy9/HFaAQPp+kEQyV0DRhHDm2GNjFMSUO6EkIh1t3o1eLwBepXHZGcJcVkitUmZ8MHxgn7MIIwxUQVGDoJBm972o86DL9J+UwW6M8bflzJdUjCMU8qn4aYo6RhtSmMA5wL3AdbKBXeVrEUukXnMq00H3GpuNzZZn+AjQpe5gFJpSQCCfrnYCKq4uVPFXCueNh1SKzybzOIwAZl/CiYM+Sgh00pyMsNPDHcVxxkxsrLjgspjfq8i2QgMWnjoJy4BQ+GXn0VL22tVtcRbLd/bIj3NkFdf0uGE1gPdys1aq+X8pwokEUbh9eYkKoMbfvGe/gbr90ZwJqikrDd0VFlnshZ2kxeWzJm799QGHbb7b3QEmqE5gyVsftFnguL/kDVVBpRng6sox7tKEdNaOidDlDyX2fy3fMJN7LtlEdwGz2mCijI0CEtiuCWRiKAAfTPilgsDCxl4/P/VvgkaGlWsaBy3Q==

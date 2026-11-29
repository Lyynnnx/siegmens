"""Deployment credentials: ensure_env.py and the generated docker-compose.yml."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

CODE_DIR = Path(__file__).resolve().parents[1]
DEPLOY_DIR = CODE_DIR / "docker-deploy"
STRONG = "Zr8w-kQ3mT_vN6pLx0aYd9HcB2eUfJ4s"


@pytest.fixture
def ensure_env(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("ensure_env_under_test", DEPLOY_DIR / "ensure_env.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.delenv("AUTH_TOKEN", raising=False)
    return module


class TestEnsureEnv:

    def test_creates_a_valid_random_token_once(self, ensure_env, capsys):
        assert ensure_env.main() == 0
        first = ensure_env.read_env_file(ensure_env.ENV_FILE)
        assert first and ensure_env.validate_token(first) == first
        assert first not in capsys.readouterr().out

        assert ensure_env.main() == 0
        assert ensure_env.read_env_file(ensure_env.ENV_FILE) == first

    def test_generated_tokens_differ(self, ensure_env, tmp_path):
        ensure_env.main()
        first = ensure_env.read_env_file(ensure_env.ENV_FILE)
        Path(ensure_env.ENV_FILE).unlink()
        ensure_env.main()
        assert ensure_env.read_env_file(ensure_env.ENV_FILE) != first

    def test_keeps_an_existing_good_token_and_other_settings(self, ensure_env):
        Path(ensure_env.ENV_FILE).write_text(f"OTHER=1\nAUTH_TOKEN={STRONG}\n", encoding="utf-8")
        assert ensure_env.main() == 0
        assert Path(ensure_env.ENV_FILE).read_text(encoding="utf-8") == f"OTHER=1\nAUTH_TOKEN={STRONG}\n"

    def test_appends_without_touching_other_lines(self, ensure_env):
        Path(ensure_env.ENV_FILE).write_text("OTHER=1", encoding="utf-8")
        assert ensure_env.main() == 0
        lines = Path(ensure_env.ENV_FILE).read_text(encoding="utf-8").splitlines()
        assert lines[0] == "OTHER=1" and lines[1].startswith("AUTH_TOKEN=")

    def test_an_empty_example_value_gets_a_token(self, ensure_env):
        Path(ensure_env.ENV_FILE).write_text("AUTH_TOKEN=\n", encoding="utf-8")
        assert ensure_env.main() == 0
        assert ensure_env.read_env_file(ensure_env.ENV_FILE)

    def test_refuses_a_weak_token_in_the_file_and_leaves_it_alone(self, ensure_env, capsys):
        Path(ensure_env.ENV_FILE).write_text("AUTH_TOKEN=secret\n", encoding="utf-8")
        assert ensure_env.main() == 1
        assert "placeholder" in capsys.readouterr().out
        assert Path(ensure_env.ENV_FILE).read_text(encoding="utf-8") == "AUTH_TOKEN=secret\n"

    def test_accepts_a_token_from_the_shell_without_writing_a_file(self, ensure_env, monkeypatch):
        monkeypatch.setenv("AUTH_TOKEN", STRONG)
        assert ensure_env.main() == 0
        assert not Path(ensure_env.ENV_FILE).exists()

    def test_refuses_a_weak_token_from_the_shell(self, ensure_env, monkeypatch):
        monkeypatch.setenv("AUTH_TOKEN", "secret")
        assert ensure_env.main() == 1
        assert not Path(ensure_env.ENV_FILE).exists()


class TestGeneratedCompose:

    def test_no_literal_token_and_every_service_reads_it_from_the_environment(self, tmp_path):
        yaml = pytest.importorskip("yaml")
        (tmp_path / "team_id.txt").write_text("1\n", encoding="utf-8")
        run = subprocess.run([sys.executable, str(DEPLOY_DIR / "autocompose.py")], cwd=tmp_path,
                             capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stderr

        services = yaml.safe_load((tmp_path / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
        assert services["controller"]["environment"]["SIMULATION_GUARDRAILS_ENABLED"] == "0"
        for name, service in services.items():
            variables = service.get("environment", {})
            key = "AUTH_TOKEN" if name.startswith("rack") else "CONTROLLER_AUTH_TOKEN"
            assert variables.get(key, "").startswith("${AUTH_TOKEN:?"), name
            assert "secret" not in str(variables).lower().replace("auth_token", ""), name

    def test_the_committed_compose_file_has_no_literal_token(self):
        text = (DEPLOY_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        assert "AUTH_TOKEN: secret" not in text
        assert "SIMULATION_GUARDRAILS_ENABLED: '0'" in text
        assert all(line.split(":", 1)[1].strip().startswith("${AUTH_TOKEN:?")
                   for line in text.splitlines() if line.strip().startswith(("AUTH_TOKEN:", "CONTROLLER_AUTH_TOKEN:")))


class TestImageHygiene:

    def test_dockerignore_keeps_secrets_out_of_the_build_context(self):
        rules = (CODE_DIR / ".dockerignore").read_text(encoding="utf-8").splitlines()
        assert "**/.env" in rules and ".venv" in rules
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=979711cf1f03cdf2aa6656e34f40d673a5db0bd3c46629abe3501f6656a184ed62185d707a6d76a95fdaccfc699fd14ff702116c289432598673cc95b962fb82 sig=QlTWFXjzIlqca7NwVjMTw/YGtM/Kt0oGpDTrSV+oHFQ2b4FeQsvxkgQUUBtEYekDPhUH8TJOaxzxSDD+q5EB6w/g9pEAz9/Ae4NO2kD0qdVW474LRd/Lc+xBDOROFSuHFd/OA4VnKC8JK4ySdhSS7Cpq8szt5Lu9tmuFDuF9Ru2vNta4y/NBU8vYtUq3BPMkk/CJNGq/CvdksRxBhcwuUqjzZPgDMt+NhYnwkVjW8GOM7R51TFV4nrfcFifT3F+9Om8Wp9zOyCpj0rNilXoSzbUKmZzAy8G2XelGYeurBLRVnVALaqclKFdhvJ+BYnX+/S6zLTBb4jTyGLqj1VZIZsDUukvJ+3/RpZ8xoRWF3HmpT6XRDf7DgJ/P8KllJQ+NBayy0nku+ACbMOE31RRVn30NFctR7NpGGTO+DuWwoM8Jg+VwCBgcitlQQYo7ESTGe2+voCTzdcbvogxNOJpdtvCVvXgG8Xz8ZxQTuvco0sdFH5sWKy/z34vvEzPWbHHKOTHWk5O+rNZVXKQyYuooUQhV+RVwKzItoUtud0SQJ/ogc0ZnHxsQ1q4kJ7X4PjyhUW3hM7K0Lc2qFU6IOmn5A8jkDQOW3eVafeLvcjYuvAlOhEtcgKJGu4XjYBU6PXAWgfWXcRBGBGqkVpSTDcX82ro8T+5NdDY3oMhKMHIcsq9CXPIA0BucRTiJpV16iu/SwpcA0SZWrQ/L4kBGHTQAREj0LaR6jpNje0chMd9A3emSo9+3PmWlAAj3VuxkUB/vzMbCGZhQkgcngNyqJXrQ6QeN2c4+hljwLcw1itp/DtY1KU312GSlvXNwFGNC17gVnwAxaamFdpDitp7ODKksyFSmWrUHZYG7M7H+uRxNqtHJUVhguNdubCO5p9FkSBWbcaPF/BVk2Q5u/XfCQc8cydZoQJBeLzkMT1nw2MUHI2BCzs8iGbo1HY7wDqqCKxnnXD2Ry2LCd1dTySkb4p99f1Ed/6wy+dJibsqK7RrMsenyzQqIq2q3Bh3We5hgHEUcaqm+K9UCbMBJFP+ljOkVNBkE4DkclvCUNfg8bx6Caf88ncJaSHXr2BObWSaCTF6S+uyR66o7LVny7xEZDAo2EXVJ0eMIjiv+Eaj4FvJkw25JP0HnpRhQVF8YkPjPoXJEyxZY8Wj8X9b0Lgna6Y0LTILgAwb2GChHTzCpYiMvJ5M2ejWSeAK3QsjaeFZy8QOPKa9WrUIm2Mz53kwcUlERG3s9sWFKTdh6YLT5HM/kUlYMTg0DXkuvpgXnzMSOny6mQlvtBWY9m/HyZBy9AieIJiflRIli1QoL17Acr6Ydgzl3N2YAR26OEmRTx7D3BWfQ8o5yXKeirN/3uyxhDFKPCg==

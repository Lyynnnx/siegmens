"""Check deployment archives in an isolated extracted layout."""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PACKAGER = ROOT / "scripts" / "package_deployment.py"


def test_archives_include_runtime_dependencies_and_startup_helpers(tmp_path):
    output = tmp_path / "archives"
    subprocess.run([sys.executable, str(PACKAGER), "--output", str(output)], check=True)
    agent_zip = output / "HackaTUM11-Agent-VM-Package.zip"
    datacenter_zip = output / "HackaTUM11-Datacenter-VM-Package.zip"
    readme_zip = output / "HackaTUM11-README-Package.zip"

    for archive in (agent_zip, datacenter_zip, readme_zip):
        with zipfile.ZipFile(archive) as bundle:
            assert bundle.testzip() is None
            assert bundle.read("LICENSE.md") == (ROOT / "LICENSE.md").read_bytes()
            assert not any(name.lower().endswith((".ova", ".pem", ".key", ".crdownload"))
                           for name in bundle.namelist())
            for info in bundle.infolist():
                if info.filename.endswith(".sh"):
                    assert info.create_system == 3
                    assert (info.external_attr >> 16) & 0o111

    agent_root = tmp_path / "agent"
    with zipfile.ZipFile(agent_zip) as bundle:
        assert {"datacenter/code/api/__init__.py", "datacenter/code/api/credentials.py"} <= set(bundle.namelist())
        bundle.extractall(agent_root)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["AGENT_TOKEN"] = "test-only-token-not-for-deployment"
    helper = agent_root / "agent_hermes" / "local-deploy" / "ensure_env.py"
    run = subprocess.run([sys.executable, "-I", str(helper)], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr + run.stdout
    env["AGENT_TOKEN"] = "secret"
    run = subprocess.run([sys.executable, "-I", str(helper)], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=30)
    assert run.returncode != 0
    assert "placeholder" in run.stdout

    with zipfile.ZipFile(datacenter_zip) as bundle:
        assert "datacenter/code/api/credentials.py" in bundle.namelist()
        datacenter_root = tmp_path / "datacenter"
        bundle.extractall(datacenter_root)
    code = datacenter_root / "datacenter" / "code"
    env["AUTH_TOKEN"] = "test-only-token-not-for-deployment"
    env["CONTROLLER_AUTH_TOKEN"] = env["AUTH_TOKEN"]
    for deploy in ("local-deploy", "docker-deploy"):
        run = subprocess.run([sys.executable, "-I", str(code / deploy / "ensure_env.py")],
                             cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr + run.stdout
    env.pop("SIMULATION_GUARDRAILS_ENABLED", None)
    run = subprocess.run([sys.executable, "-I", str(code / "docker-deploy" / "autocompose.py")],
                         cwd=code / "docker-deploy", env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr + run.stdout
    assert "SIMULATION_GUARDRAILS_ENABLED: '0'" in (
        code / "docker-deploy" / "docker-compose.yml"
    ).read_text(encoding="utf-8")
    with zipfile.ZipFile(readme_zip) as bundle:
        assert bundle.read("private/code_signing/HASHES.md") == (
            ROOT / "private" / "code_signing" / "HASHES.md"
        ).read_bytes()
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=db6a56750acdbc1e54d908317e89ebf191c394cdc4ce039e92b7d50d810d6299383835b30bf687409fe336661a1173929af544cbdde33c0a161e21a0477af0ce sig=T7XIZ9pnJpJLC3LoDF3AVY7poc1QBATDYP6wExD3FnLZ7XprwSqd/7QsmVRt+3UTZuLaNpgAoeLxFqdAVVVCGIdbTcoOzGIAjQFd1nfrz5DGCxbarOdekxwPkhlfo7nrWZcErRUDOpDA2iM2CvBnNiy5tNYfMUiUvnfw5MYHHv9Z6ex8dTGwvMBfS959a/1C1Ntq4/b2j2XWWr1BWoMowHAYSU29Exu6t6ydWtxaqAz+vLWzAZrCXCUq1EUHKvv85/wH7NTjSC3WA2kMJh0hjCARd8lhvDp7i5rpEyGoTxEWjohfkM0jAIzjtkcd5aVeDf+A0698BNBdHOgBfuKXJodZMll/XyWCa7JfCxMzcLoJUb0cgU6vDzemNYuDR3D7GQryANzuqcRX/z5P0lnWPcjFlvU0ocJzry/lr11b1O98342tH/DBIQTrsQlmjLS7uH3O00RsWEZaLiIcVjizu9cOrowgIfA/HmpiSLBNs+chAqDyjQcwDKhpXXEBMpF/NZbk4O9tQcR3GpvM86EaqU6U7GAzZuDId9Ovjtw9RmSxmt88/O6dUaErqVdduH8gBtgBpypvVi2nkclwDyt6DyWRX0iNMmh3r0zoqG5+HS5fNYXUEu0Hdnsm0dAj6e/Jlo0TWdrkwUVFe2mxWUczXUjbegVGLp4dkYfnBI05FB6LiMRG6BpD4npE7AYEEo7aaZk1SClJjbSylEJNjZ4gKL94guu3/YwTn+m+wQlb2dM8xtwNOzBsQ2wmPN5C0ih+MPku8bHET8Qo2NBZow30rlPsDQJzEykiU4thVNpzc5PItAMcMcOPC9MKih1F41iFMlmLj0vKavd5qnCGye6xOSJp7sNermjqp7p/Ja1SrAzaNH9cc2JIdhXQsNHBz+1KqAakIiNeVl9n3cWzn2Eegv/AJ0ocLBzopkf1+0X2UA6wtuN0vFslPW/d43PG7AAoBBYHJXyM2eKbVxOFiiBuj6NbcqP4GKdDxhQGIBHLDhkXeRP1UBVX8VYud/O69n3I5MV7wlj9XdUIzM0KN75X800bz9RFSfFkDjMoHdq9A6loIsD8rfGvp0OyKjm6+a7RGqdsWrjtE76lAfZRWrCuDtHtV/zogOzZJd4iXaDUd5aKbdEFNLIfacpW4+HN9s380jVeCPaCDmp7HoeitaWE5jijgngiFVX3m8DaUeVaicX6yI2xnC/KELvlR9xJNznN3qWxHRTILaPxNa1q3JuNe54G5v4Bvkkf3sgMHDRgLz7hL1CWMhsnegcTvwTTJvG58QUGY8gaNLHJFDvICAu4YouP41eN2RPTRj5OJLgt4dsMy6K7pVPHS5swbqdUP3sgC0wYO0UEBZHKSU0TmN2aTQ==

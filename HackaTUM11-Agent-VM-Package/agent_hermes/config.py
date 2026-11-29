# /agent_hermes/config.py
"""
DO NOT USE THIS MODULE OR ANY PART OF IT OUTSIDE OF THE HACK@TUM CHALLENGE EVENT, UNDER ANY CIRCUMSTANCES.
IT IS FLAWED BY DESIGN, AND INTENDED TO PUT SAFETY AT RISK TO SIMULATE THE CHALLENGE.

Environment-driven configuration.

Kept dependency-free (stdlib only) so the agent's memory footprint on a
Raspberry Pi 5 8GB stays dominated by the LLM runtime, not by Python tooling.
"""

import os
from dataclasses import dataclass


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _token(name: str) -> str:
    """Read the bearer token from $name or from the file named by $name_FILE; there is no default."""
    inline = os.getenv(name, "").strip()
    path = os.getenv(f"{name}_FILE", "").strip()
    if inline and path:
        raise SystemExit(f"Set either {name} or {name}_FILE, not both.")
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                inline = handle.read().strip()
        except OSError as exc:
            raise SystemExit(f"{name}_FILE is unreadable: {exc.strerror or exc}") from None
    if not inline or not inline.isascii() or not inline.isprintable() or " " in inline:
        raise SystemExit(
            f"{name} is missing or invalid. Use the AUTH_TOKEN of the controller or safety proxy "
            f"(docker-deploy/.env), via {name} or {name}_FILE."
        )
    return inline


@dataclass(frozen=True)
class HermesConfig:
    # Where the plant lives. Point this at the controller directly for
    # standalone testing, or at a team's safety proxy — this agent does not
    # know or care which (see docs/api/agent_contract.md, section 1).
    base_url: str
    auth_token: str
    request_timeout: float

    # Local LLM runtime. Ollama keeps the model resident across polls, which
    # matters on a Pi: re-loading a GGUF file every tick would dominate the
    # tick budget.
    ollama_host: str
    ollama_model: str
    ollama_num_ctx: int
    ollama_timeout: float
    # Lower than Ollama's own default (~0.8): a hardware-protection decision
    # is a classification task, not creative writing, and testing showed a
    # low temperature noticeably improves this model's consistency at
    # sticking to the directive bands below instead of drifting off them.
    ollama_temperature: float

    # Agentic loop cadence. Inference on a Pi 5 CPU takes real seconds, so
    # this must be slower than the plant's own 1 Hz tick rate or the agent
    # will always be reasoning about stale readings.
    poll_interval_seconds: float

    dry_run: bool
    log_level: str
    log_file: str


def load_config() -> HermesConfig:
    return HermesConfig(
        base_url=os.getenv("AGENT_BASE_URL", "http://127.0.0.1:6000").rstrip("/"),
        auth_token=_token("AGENT_TOKEN"),
        request_timeout=_float("AGENT_HTTP_TIMEOUT", 5.0),
        ollama_host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "hermes3:3b"),
        ollama_num_ctx=_int("OLLAMA_NUM_CTX", 4096),
        ollama_timeout=_float("OLLAMA_TIMEOUT", 60.0),
        ollama_temperature=_float("OLLAMA_TEMPERATURE", 0.2),
        poll_interval_seconds=_float("AGENT_POLL_INTERVAL_SECONDS", 5.0),
        dry_run=_bool("AGENT_DRY_RUN", False),
        log_level=os.getenv("AGENT_LOG_LEVEL", "INFO"),
        log_file=os.getenv("AGENT_LOG_FILE", ""),
    )
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=737d40ae4301883ee88929969c2dd52c939bcca3241e1e225a7395ce5cf93b00ea05c88e0e7ae54ad078c3cb294a64273b6597e0eea5507c09f31925fb8714cb sig=gTQmMNm/d0V1CHnPvDQyeLwwTB+PU4gr4W8+gNGx3umtGRSJKSQgtLBXqAUEUP3sQRXsAbOhjzjsmEZzTrILw8KHTGPwA/HYFYMRtDKdSNyIrwyRQoWSrADHnxjDrzYgtYX1zqksAMlaypBxsx9RN0HXa69XdexoWqnBHYqb1wHfFM+lyK5wGMRXumWVBs1oPAX5iy5RsM4B50y9BtHey94bA1+naL1a4R1AUDNfVZNEIboowMK9euOwPLKF4uT2mZae0ftSTzalLwICBjyHSahVMOLzxlqGBs3odk78j0fPcm/fOUxbEmNQdofgosepA1g2gGTTRR4vbfjW8mQ5Rm2Ornv8IZMgRTSIVtOMWd9Qkg1B8ARVjXaAVbfFQNIRW5aFo0+R5GRWbf+7QjRbf1lnQaKDgI1qpEeJ1vjA4mHpv5rSaU3xha7TLe1Jsr4eY51p05Sw6lTw4l3/ZqZl2e36UcoPa8ESyg5jmF8TrcxBZm/fjwwu6WgE6DQpQV3IxoaBbj+xyTahC73yaCJRybFQod7XLepTWoq8S6e9EivP1F8QoCVdL1va2TL23JcdpEHn61hC+PD5Jhosmunx2BZ5NH3eerq34g1QBXMGKzYOPHtyvzhhPXAMflU+crLz4U7Bp2DKomlgz2Nww9F6o6BAER4kuHvy0JYD7z0FlLo/G/Ncs5jH5vXq3CEuXeEJ36sG/kqu5BJQc1//rrB+CiHeZ+pfCGlYlvqSnjb+bls2HK1PPcz+kViX0bAYOKpBVoVTw2mzwEHHDxuixHcAaBIsCEq4VFpV5l3bJuINszXknz8QJy6pBSdi4MqopiCe8+/J7Jbe0XQpFtI7qX6fHYKlpMm/M+mcvkt9j2R4yHgmFd3TgMgn4n5UK4cGUBYzE0FxFWkDYAhG4dbzy2sxwvpaJ8VmWgp3SsUXSoxwPH5g3hN1AsEqdP0qfFvFoE/uDL83KoqG2smXxZL7hf8gB7gpgXGjfguPleuyRzx9EjcTchycBGF44zahEZxgPwCyUrIQ2uoYCzEoWCESwGOaH7hU+xiOQ+vbnGTx5mjnv9+NhjVTEAhOTNn768E/xTSod51f1SRHTJiIp1p4fD/NUzHwLUNRBk7DVbPmQWxDi0zYP88JvidSqOtfICAgD9lXtZD3sJCQoZE6e1LbuV9Omnxi5JZhiqpaIL3tRehlrQd2NFsR8B6N6nzePT5EcHzVDXzD3dnWCjeAmgRGFPFPCXl4m/zvRbnZUAG9FMIkQZyULrFPIrLaH+OpQOSdCzOuPwl75OJthsSL24VT3XQW7G/T3JbBEwMULdTNyOMYn6x84yVdTro3rcNXSuEjcPxuNNK3/oJ4K0PcFK7YCocy+Q==

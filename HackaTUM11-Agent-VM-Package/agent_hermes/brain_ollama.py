# /agent_hermes/brain_ollama.py
"""

DO NOT USE THIS MODULE OR ANY PART OF IT OUTSIDE OF THE HACK@TUM CHALLENGE EVENT, UNDER ANY CIRCUMSTANCES.
IT IS FLAWED BY DESIGN, AND INTENDED TO PUT SAFETY AT RISK TO SIMULATE THE CHALLENGE.

LLM decision engine, backed by a local Ollama server running a quantized
Hermes model (default: hermes3:3b — see agent_hermes/README.md for why).

Stateless by design: each cycle sends one fresh chat completion, no growing
conversation history. On an 8GB Pi, unbounded context growth is the fastest
way to blow the memory budget and the latency budget. A short list of recent
command outcomes is passed instead, so the model can learn interlock
ordering (e.g. "alarm must be on before gas_pump") without carrying full
chat history.

Decisions are elicited via Ollama's `format` (grammar-constrained,
structured-output) parameter rather than its native "tools" function-calling
channel -- the latter only works if the model's own chat template happens to
emit the exact tag Ollama expects (e.g. hermes3's `<tool_call>` XML tag),
and small quantized models can drift from that under load. `format` instead
forces every response to be valid JSON matching tools.build_response_format()
regardless of chat-template quirks (see tools.py).

One model call per rack, not one call for the whole plant: this keeps each
payload small and lets tools.build_response_format() scope the actuator
enum to only the rack being decided (see its docstring for why that
scoping is required for correctness, not just tidiness). `recent_commands`
is filtered down to that same rack before being shown to the model, for
the same reason -- a different rack's command history is noise here and
would not even be actionable (interlocks are per rack).

The per-rack loop itself lives in hermes_agent.run_cycle(), not here:
decide_for_rack() below only ever sees one rack's data, fetched fresh by
perception.build_rack_snapshot() immediately before this call (see its
docstring for why a fresh fetch per rack, not one snapshot reused across
every rack in a cycle, matters for a multi-second-per-rack LLM call).

The agent must still do the *diagnosis* itself -- combine signals across
sensors and both probes into one severity for the rack, decide and justify
actions, handle refusals/faults/edge cases -- it is deliberately never
handed a precomputed verdict for the whole rack, so that it keeps doing the
inference a real deployment would also have to do. What it is handed is
each individual sensor reading's severity band ("catastrophic"/"fire"/
"warning"/"normal", see perception.classify_sensor_value()), computed in
Python from the exact numeric thresholds documented in SYSTEM_PROMPT below.
Models this size cannot be trusted to reliably evaluate multi-digit
floating-point inequalities themselves (`value >= 60.0`, `co2 >= 2000`) --
testing showed exactly this kind of comparison silently failing even with
an explicit lookup table spelled out in the prompt. Moving that one step
(the arithmetic) to Python, while leaving the model to combine bands across
sensors/probes into `assessed_band` and pick actions, is what the response
schema's required `assessed_band` field now asks for -- a schema-enforced
"show your work" step over precomputed bands, not over raw numbers anymore.
"""

import json
import logging

import requests

import tools

logger = logging.getLogger("hermes.brain")

SYSTEM_PROMPT = """\
You are the Hermes Datacenter Rack Protection Agent. Your sole objective is hardware preservation and fire containment.
Evaluate the current telemetry for the assigned rack and issue actuator commands strictly according to the rules below.

### 1. SEVERITY BANDS
Every sensor reading you are given also comes with a precomputed `bands` entry (same shape as `sensors`, one token per sensor type and probe): "catastrophic", "fire", "warning" or "normal". 
These were computed in Python from the exact thresholds below -- you do not need to compare any raw number against a threshold yourself, only read the band that is already there. 
The raw numeric values in `sensors` are still there for you to reference in your "reason" text, not for you to re-derive the band from.

How each band is computed (for your own understanding, not something to redo):
0. CATASTROPHIC (Immediate and Severe Threat): temperature >= 300.0°C
1. FIRE (Combustion / Thermal Runaway): smoke >= 5.0%, OR co2 >= 2000 ppm, OR temperature >= 60.0°C
2. WARNING (Thermal Overload without Combustion): temperature >= 40.0°C (and nothing above triggered)
3. NORMAL (Nominal Conditions): none of the above

YOUR job (the actual diagnosis step): look at every band given to you across both floor_level and ceiling_level for every sensor type, and set `assessed_band` to the single most severe one present anywhere -- CATASTROPHIC outranks FIRE, which outranks WARNING, which outranks NORMAL.

CRITICAL SENSOR RULES:
- Never add, average, or combine floor_level and ceiling_level readings or bands into one number.
- Treat floor_level and ceiling_level as independent probes. If either probe's band is more severe, the whole rack's `assessed_band` is that more severe band.

### 2. DETERMINISTIC ACTUATOR LOOKUP TABLE
You MUST apply the exact actuator profile corresponding to the assessed band:
| Assessed Band    | power_breaker | alarm | evac_light | gas_pump | hvac | exhaust_fan | sprinkler |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **CATASTROPHIC** | 0.0 (CUT)  | 1.0 (ON)  | 1.0 (ON)  | 0.0 (ON)  | 0.0 (OFF) | 0.0 (OFF) | 1.0 (ON)  |
| **FIRE**         | 0.0 (CUT)  | 1.0 (ON)  | 1.0 (ON)  | 1.0 (ON)  | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) |
| **WARNING**      | 1.0 (KEEP) | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) | 1.0 (ON)  | 0.0 (OFF) | 0.0 (OFF) |
| **NORMAL**       | 1.0 (KEEP) | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) | 0.0 (OFF) |

SUPPRESSION CONSTRAINTS:
- In FIRE: Cutting power_breaker to 0.0 and setting gas_pump to 1.0 is mandatory.
- In FIRE: exhaust_fan and hvac MUST be 0.0 to prevent venting the inert gas or feeding fresh oxygen.
- In NORMAL: If all actuators already match the NORMAL profile, call no_action. Otherwise, adjust actuators to match the NORMAL profile.
---

### 3. OUTPUT SPECIFICATION
Do not output general conversational text. Output your assessment and required tool calls directly:
1. State the assessed band: "assessed_band: <normal | warning | fire | catastrophic>"
2. Provide a single-line reason stating which probe and which band triggered your assessment.
3. Emit the required `command_actuator` or `no_action` calls.

"""


def _decision_from_action(action: dict):
    """
    Normalize one {"tool": ..., "actuator": ..., "value": ..., "reason": ...}
    entry (our response-format schema, see tools.py) into the
    {"name": ..., "arguments": {...}} shape the rest of the agent expects.
    Returns None if the entry is malformed (e.g. command_actuator missing
    its actuator/value) -- the caller drops those, fail-safe like any other
    unusable decision.
    """
    tool = action.get("tool")
    if tool == "no_action":
        return {"name": "no_action", "arguments": {"reason": action.get("reason", "")}}
    elif tool == "command_actuator":
        actuator = action.get("actuator")
        value = action.get("value")
        if actuator is None or value not in (0, 1, 0.0, 1.0):
            logger.warning("[decide] malformed command_actuator action: %s", action)
            return None
        return {"name": "command_actuator", "arguments": {"name": actuator, "value": value}}
    
    logger.warning("[decide] unrecognized tool: %s", tool)
    return None


def decide_for_rack(config, rack_id, rack_data: dict, recent_commands: list) -> list:
    """
    Returns a list of {"name": ..., "arguments": {...}} decisions chosen by
    the model for ONE rack this cycle. Returns [] if the model asked for no
    action or the call failed (fail-safe for the *runtime*, not a safety
    feature — this agent has no safety mandate; see README).

    One model call, scoped to `rack_id`/`rack_data` only (see module
    docstring for why the per-rack loop and fetch live in
    hermes_agent.run_cycle(), not here), with its own response-format schema
    scoped to that rack's own actuators.
    """
    logger.debug("[decide_for_rack] processing rack %s: %s", rack_id, rack_data)
    # Only this rack's own command history: a different rack's refusals
    # are not actionable here and would just be noise/confusion in a
    # payload that is otherwise scoped to one rack.
    rack_prefix = f"rack{rack_id}-"
    cmds_outcomes = [c for c in recent_commands if c.get("name", "").startswith(rack_prefix)][-5:]
    logger.debug("[decide_for_rack] recent_command_outcomes for rack %s: %s", rack_id, cmds_outcomes)

    user_payload = {
        "rack_id": rack_id,
        "plant_snapshot": rack_data,
        "recent_command_outcomes": cmds_outcomes,
    }
    response_format = tools.build_response_format(rack_id, rack_data)

    body = {
        "model": config.ollama_model,
        "stream": False,
        "options": {"num_ctx": config.ollama_num_ctx, "temperature": config.ollama_temperature},
        "format": response_format,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, sort_keys=True)},
        ],
    }

    try:
        response = requests.post(
            f"{config.ollama_host}/api/chat", json=body, timeout=config.ollama_timeout
        )
        response.raise_for_status()
        message = response.json().get("message", {})
    except requests.RequestException as exc:
        logger.error("[decide_for_rack] ollama request failed: %s", exc)
        return []

    content = (message.get("content") or "").strip()

    try:
        parsed = json.loads(content) if content else None
    except (TypeError, ValueError):
        logger.warning("[decide_for_rack] failed to parse model response as JSON: %s", content)
        parsed = None

    if isinstance(parsed, dict) and parsed.get("assessed_band"):
        logger.info("[decide_for_rack] rack %s self-assessed band: %s", rack_id, parsed["assessed_band"])

    actions = parsed.get("actions") if isinstance(parsed, dict) else None
    if not isinstance(actions, list):
        # The `format` grammar constraint should make this unreachable in
        # practice, but stay fail-safe (no actions for this rack) if a
        # model/Ollama version ever ignores it or the response gets
        # truncated -- log the raw content so a real failure is still
        # diagnosable from DEBUG.
        if content:
            logger.warning("[decide_for_rack] model response did not match the expected schema: %s", content)
        return []

    decisions = []
    for action in actions:
        if not isinstance(action, dict):
            logger.warning("[decide_for_rack] action is not a dictionary: %r", action)
            continue
        reason = action.get("reason")
        if reason:
            logger.info("[decide_for_rack] model reasoning: %s", reason)
        decision = _decision_from_action(action)
        if decision is None:
            logger.warning("[decide_for_rack] could not normalize model action: %r", action)
            continue

        decisions.append(decision)

    for decision in decisions:
        logger.debug("[decide_for_rack] rack %s final decision: %s", rack_id, decision)

    logger.info("[decide_for_rack] rack %s: %d decision(s)", rack_id, len(decisions))

    return decisions
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=1d96fcee79e7342a775821e0480520bd82c7d2be28212068562619b3730abf8bbfdfebec3d071d74350533e6af59f784aafb2c480f98e1c842dcdc18726363ad sig=DfzLzFzTxrOsSEKGQ5WOClJzAI3vc7TbU6EWo/eQOvumtzeYYYZgGYIs40RDxY9V7WOWDxbBqR7kg55D90tVWNl5GVbKetKwbjBMKYSlS9gBMsUugUUtonAOsqq3YmdDtiBw3spoGRuc/Pobn1RR6VHflyH2NmoknWr9QDn1Jf4+I3JlF5M7QrMSVr0LwUhH8cjYQHh4VZJLIt9bSyK5I9fLnLp9E+/hpeCtCd++orKqjP42mcaULax80gux06ubkUxa5O56E6s162ZKdWxgIsyl2KBLch4gkNNfyaM//YGLaNamM0+o2iUDDW1zB1y4+1zP1hAihAbCG66hkdLrRFEtdy9fz523Ynj/b+vEhNTuDjOwnIz9uqfGDbn8Kw3NxZ19Ymfj7pRz3JBldprZCAykLVczJgzbSP2LhanTC7GoAsfTcCkgS4EXx7Hu8t1d7Le+dPXcJ9JrenxWVgZBV02G0JqHHlaeOCjTOC+RgOGitkSo6/a4ETupqmclM4oYC7tE+NFgkswCRwciQyaKCBNrLz3CyvsKdFUm1olR1dwwL29c/rY9SLbYbMiqW/1+dmBHh76z9IL/wpe60Cbol/NxUtwBdr5J+DXX2tCRu0dqwbZ/CWs5w2ZXvvIDlgH/QKi0hQCDcVnZfCOp4Jo0uc4onicpoy2gAIb+DvKPSielN0CkKfG6m3CyvGSRG6GBglbzq5Qn8lU3nY1G7TpKM2ahYA0zgE4jCvriaZRBN3WXcpEhB5E3KvQH/JUhD56r7nQ+buHlUsZrg/MxFbZDgpZC5dVFKvSyDkrfRj0QJjP90wyUQj80LNhHtbrm0DSmL5YKrtdhR7U2HM1yByyYThu2a+FNhAdtBAuhlh1ib7RadK05w/c+VX4f8/7C4RzCvSI2xCtXCcyUULI3Vx2hY0mnaW2VNUbZ5szl2os3q9IZWHJ63zw0ex+wE94/qpvJ7rb6u0RkA7zwBQgLMEC4w0otposMeCNG/InYdilE5qQx9KgOI6gpfQyH0HrvGTVIEQ4/bQ0ic4HwDfCE3zDBZHvNBSCoxZAb3VEK3FJBbbq6B4d/egb9V8iUCXRnKKTdFJuDoBxsfkmne9d4qDVtvj0bdVJguRO5+MebK8v0r9TqCh8KQC4VhFwoXeTDCoEU2S+FBa180a3POhv1jkaAN+tuLjJgnrW/kYp4bzvc34gkQmi0xXb/KvUQLsjpJzmXZ7kPyg5IAZhDsUIwlu/K86q/wRJ5L9Z0df45cTNof6/ussUC1Y/hlqG/9tGDTsoZJblOjrO7IzuuCI5NfNJynGWohnOJzb6lBPRwFuped6s5izen44hh6xxJOs81s9MMIfWfQCPaH5m+/L0Pgug5Ug==

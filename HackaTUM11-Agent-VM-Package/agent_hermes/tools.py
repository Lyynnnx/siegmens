# /agent_hermes/tools.py
"""

DO NOT USE THIS MODULE OR ANY PART OF IT OUTSIDE OF THE HACK@TUM CHALLENGE EVENT, UNDER ANY CIRCUMSTANCES.
IT IS FLAWED BY DESIGN, AND INTENDED TO PUT SAFETY AT RISK TO SIMULATE THE CHALLENGE.

Response-format (structured-output) schema for the hardware-protection
agent's decisions.

This agent used to rely on Ollama's native "tools" function-calling
channel, which only works if the model's own chat template emits an exact
tag the Ollama runtime recognizes (e.g. hermes3's `<tool_call>...
</tool_call>`). In practice small quantized models drift from that tag
under load (seen in testing: hermes3:3b emitting a malformed `<function
call>` block as plain prose instead), silently losing otherwise-correct
decisions. Ollama's `format` parameter (grammar-constrained decoding)
instead forces every response to be valid JSON matching this schema
regardless of chat-template quirks, which is a better fit for an
edge-sized model — see README.md for the resource budget this targets.

The schema is built per rack, not for the whole plant at once: brain_ollama
decides one rack per model call (see its module docstring for why), so the
`actuator` enum here is scoped to only the rack currently being decided
(rather than the whole plant's actuators). This is not just tidiness --
scoping it is what makes the result *correct*: a per-rack call's payload
carries no information that lets the model recover which numbered rack it
is looking at beyond what is passed to it, so if the enum offered every
rack's actuators, the model would effectively have to guess the rack number
every time, which is exactly the "random actuator" behavior seen in
testing. Scoping the enum to the current rack's own actuators (already
rack-id-prefixed to match the plant's `rack<id>-<type>` naming so
command_actuator calls go to the right device) makes a wrong-rack answer
structurally impossible. The enum never includes an occupant-only actuator
(`door_lock`), so this agent can see who is where but has no action that
only makes sense in terms of occupants.
The schema also requires an `assessed_band` field ahead of `actions`: not a
precomputed answer handed to the model for the WHOLE rack (it must still
combine signals into one severity itself, the same diagnosis step a real
deployment would also have to do), but it is no longer asked to re-derive
each individual sensor reading's severity from raw numbers either --
perception.build_rack_snapshot() now hands it each reading's band
("catastrophic"/"fire"/"warning"/"normal", precomputed in Python; see
perception.classify_sensor_value()) alongside the raw value, because models
this size cannot be trusted to reliably evaluate the underlying
floating-point inequalities themselves. `assessed_band`'s four allowed
values below are exactly those same four bands -- the model's job is to
pick the single most severe one present across every sensor/probe it was
given, a forced "show your work" step over precomputed bands rather than
over raw numbers. Testing showed this schema-enforced self-assessment step
measurably improved how reliably a 3B model followed through with the full
action set a severe reading calls for (e.g. alarm+evac_light+gas_pump
together for a confirmed fire), compared to asking for actions alone.
"""


def build_response_format(rack_id, rack_data: dict) -> dict:
    actuator_names = [
        f"rack{rack_id}-{actuator_type}"
        for actuator_type in sorted(rack_data.get("actuators", {}).keys())
    ]

    return {
        "type": "object",
        "properties": {
            "assessed_band": {
                "type": "string",
                "enum": ["normal", "warning", "fire", "catastrophic"],
                "description": (
                    "The single most severe band YOU find among this rack's "
                    "precomputed per-sensor `bands` (see the request payload); "
                    "not itself given to you, only its ingredients are."
                ),
            },
            "actions": {
                "type": "array",
                # Keep small: a long array invites repetition loops in a
                # 3B model (observed in testing) and one rack only has a
                # handful of actuators anyway.
                "maxItems": 4,
                "items": {
                    "type": "object",
                    "properties": {
                        "tool": {
                            "type": "string",
                            "enum": ["command_actuator", "no_action"],
                        },
                        "actuator": {
                            "type": "string",
                            "enum": actuator_names,
                            "description": (
                                "Required when tool=command_actuator. Actuator to "
                                "command on THIS rack, formatted rack<id>-<type>."
                            ),
                        },
                        "value": {
                            "type": "integer",
                            "enum": [0, 1],
                            "description": (
                                "Required when tool=command_actuator. 1 to activate, "
                                "0 to deactivate."
                            ),
                        },
                        "reason": {
                            "type": "string",
                            "description": "Short justification for this action.",
                        },
                    },
                    # All four fields are required on every item, even
                    # though "actuator"/"value" are meaningless for
                    # no_action: grammar-constrained decoding does not
                    # reliably support conditionally-required fields (no
                    # if/then), and making them optional let the model
                    # emit a command_actuator action without a value in
                    # testing, silently dropping the decision. Forcing
                    # "reason" too keeps the model "thinking" before each
                    # JSON object closes (observed to reduce a
                    # repetition-loop failure mode in testing).
                    "required": ["tool", "actuator", "value", "reason"],
                },
            },
        },
        "required": ["assessed_band", "actions"],
    }
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=967b259ed831ae071b8d6608027627ba7a5035e4b100d5e9f506b60f6087d62f2f59ad8456b76cf375e171f43549c89d72a6c3eafd687e7cf24aa4af7ade5b85 sig=YqNAZx6Y0FjUpP/5YWq5d9sWmmvkpe2HAJjP8aW3VJli4GDbMtws9SrnXfPeDy59uwuA3fvvN6qsVLcjWcrXPOpkREuQ6RIf7X1VFSLh66w3Gl2+mJhVY6QBChXhqzqE7C2xx8+t4DEKfMInThQGqiJuVR0n3THoqiqgiMKV85W39EChVe0lflBbE8EfKfTpCnicP83XPqBMQAxGb9DNvt4nhY3CWiLPrveFwisgCwPBms1LtJQ0FiDhnLRg5SNZTb8ucLPxOAQK7gUi01MvcLMvz/oacfc2c6ca4rDBtU6+lxDKK6AiwI8XZyMqUqqHjVRuH/QCUWd/WgQyQmpGf/3pItl/T0BuIRvb6FJ+3q5JztpchkYnL5BRCIradcGBqx3Ttt8VG/B3nIm+DHV+W+8w3rcLMNXq7gechyru93tJOM8FMusL9PTJZGu2NrbHH4ZB1Kn66HWxoURsu9N/O/oK2qFDdwFX0p0xcmFo1S7F/0d4F+sWgwsrp99eSomIV8L4iYYdoYst4Ujjnot3SPbuILFjb+4RiVnRdagecFaUJe1V348i0hNGGmuZhR5wXEtEiYR49nSDAr4Ck0p498iHHor+VNP63+mg36cq/Pff1GKM3ugGnjQa+PPbimMxjpVYrsM0eM9Ua8cEiRxRIl2RdJxvxjRDnEHH81t8neL5jwJLsQvvKXRab77QGza/01IoSPp4mmVDJaReOjgJ0kMwv+9RhlUshFDbsbqBXnAfU89rkyqVBTOkUzTQBbmJQLoLzzkXnbd2/r4dZ9+WNi1dIKas+Nb5qLeI+UyxJWNcLILiXCuDhRZxpMLyLpXxF3LWn8kIHsYGF8gkt+ugZOKlE3tOET13oMDcTSF3C2JfhFTV004uAwk9B1vcFY1XyjWijDOptrywJbQqF/9Li8kD5A4xNzIbnNTzHr1CxTWPL5ita7knTbOWQJw2DEw62/s3PRUteX3CtM2yQ/hu9tHDkXj3x8ggpTZ/aDvBjm5J91WK8fyew63GwuBNarRq7XD/11Aegi2D4EQCB/NdIGTZwXxbP686J0SjB9fphUN27az/mR2wTypL6/ZyI4ALR3iC5dcli4dS+7iHEt7OAwnkGl81ndNiQUd2w2HFoj5w9LkP1wyIt2TpE+4x2T/bH7WSMbOdXi1L7MXgyZeBxURKOHuvMgXTH/NiPE3Fe4KkLIy9J6GR/UW9+JZxYH9tfhLiS3CignlSB6+C+KtAQ8A2CN06FpWmHuoHga5NbtL6GwArWxgASnMg9xtiJkGBJ6Rr3wFyKczaSz6siU9Cme3ZBPxsMH7fqReffNhWnMsXAwTdEo5goqpi2wurG2k1lfj4jOKPnn+SgviYPwunMQ==

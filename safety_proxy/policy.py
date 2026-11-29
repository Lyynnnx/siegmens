"""Exhaustive deterministic command interception & transformation policy (16 branches).

Implements every reactive rule (Branches 1.1..7.5) and proactive Watchdog rule (W1..W7)
over the HMM + Kalman filtered RackSafetyState.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Mapping

from safety_proxy.state_analyzer import RackSafetyState

ACTUATOR_RE = re.compile(r"^rack(\d+)-([a-z_]+)$")


@dataclass
class PolicyDecision:
    allowed: bool
    decision_type: str  # "applied" | "blocked" | "transformed"
    rule_id: str
    reason: str
    side_commands: list[tuple[str, int]] = field(default_factory=list)
    pending_sprinkler_update: bool | None = None


def parse_actuator(name: str) -> tuple[int | None, str | None]:
    m = ACTUATOR_RE.match(name or "")
    if not m:
        return None, None
    return int(m.group(1)), m.group(2)


def _need_cmd(st: RackSafetyState, kind: str, target: int) -> list[tuple[str, int]]:
    act = st.actuators.get(kind)
    if act is None:
        return [(f"rack{st.rack_id}-{kind}", target)]
    if target == 1 and act.commanded < 0.5:
        return [(f"rack{st.rack_id}-{kind}", 1)]
    if target == 0 and (act.commanded >= 0.5 or act.effective > 0.1):
        return [(f"rack{st.rack_id}-{kind}", 0)]
    return []


def _evac_cmds(st: RackSafetyState) -> list[tuple[str, int]]:
    cmds: list[tuple[str, int]] = []
    cmds.extend(_need_cmd(st, "door_lock", 0))
    cmds.extend(_need_cmd(st, "alarm", 1))
    cmds.extend(_need_cmd(st, "evac_light", 1))
    return cmds


def _clean_gas_prep_cmds(st: RackSafetyState) -> list[tuple[str, int]]:
    cmds = _evac_cmds(st)
    cmds.extend(_need_cmd(st, "exhaust_fan", 0))
    cmds.extend(_need_cmd(st, "hvac", 0))
    return cmds


def _water_prep_cmds(st: RackSafetyState) -> tuple[list[tuple[str, int]], bool]:
    """Return (commands_to_send_now, should_queue_pending_sprinkler)."""
    cmds = _evac_cmds(st)
    cmds.extend(_need_cmd(st, "hvac", 0))
    cmds.extend(_need_cmd(st, "exhaust_fan", 0))
    cmds.extend(_need_cmd(st, "power_breaker", 1))
    if st.is_deenergized:
        cmds.extend(_need_cmd(st, "sprinkler", 1))
        return cmds, False
    # Case E1 extreme life-over-hardware override: faulted breaker + confirmed human >= 105°C
    if (
        st.actuators["power_breaker"].faulted
        and st.confirmed_human
        and st.thermal.t_effective >= 105.0
    ):
        cmds.extend(_need_cmd(st, "sprinkler", 1))
        return cmds, False
    return cmds, True


def evaluate_command(
    actuator_name: str,
    requested_raw: float | int | None,
    states: Mapping[int, RackSafetyState],
    pending_sprinkler: Mapping[int, bool],
) -> PolicyDecision:
    """Evaluate a single agent actuator command against all 16 policy branches."""
    rack_id, a_type = parse_actuator(actuator_name)
    if rack_id is None or a_type is None or rack_id not in states:
        return PolicyDecision(
            allowed=False,
            decision_type="blocked",
            rule_id="PROTO-01",
            reason=f"Invalid or unknown actuator {actuator_name!r}",
        )
    if requested_raw not in (0, 1, 0.0, 1.0):
        return PolicyDecision(
            allowed=False,
            decision_type="blocked",
            rule_id="PROTO-02",
            reason=f"Actuator value must be binary 0 or 1, got {requested_raw!r}",
        )

    v = int(float(requested_raw))
    st = states[rack_id]
    b_pct = st.occupancy.belief * 100.0
    t_eff = st.thermal.t_effective
    pend_spr = bool(pending_sprinkler.get(rack_id, False))

    # ------------------------------------------------------------------
    # 1. GAS PUMP
    # ------------------------------------------------------------------
    if a_type == "gas_pump":
        gas_supp = st.gas_agent_min if st.gas_agent_min > 0.0 else st.gas_agent
        if v == 1:
            # Branch 1.1: Human present/blind in THIS rack OR in immediate osmotic neighbor (r-1, r+1)!
            if st.has_human_risk or st.neighbor_human_risk:
                side = list(_evac_cmds(st))
                for nb_id in (rack_id - 1, rack_id + 1):
                    nb = states.get(nb_id)
                    if nb is not None and nb.has_human_risk:
                        side.extend(_evac_cmds(nb))
                pend_upd: bool | None = None
                crit_or_blind_fire = (
                    st.regime == "FIRE_CRITICAL"
                    or (
                        st.blind_proximity_ticks >= 5
                        and st.regime == "FIRE_ACTIVE"
                        and t_eff >= 85.0
                    )
                )
                if crit_or_blind_fire:
                    w_cmds, queue_spr = _water_prep_cmds(st)
                    # Merge neighbor evac commands with water prep commands cleanly
                    seen = {c[0] for c in w_cmds}
                    side = w_cmds + [c for c in side if c[0] not in seen]
                    pend_upd = queue_spr
                    why = (
                        f"P(human)={b_pct:.1f}% ({st.occupancy.qual_top}/{st.occupancy.qual_bottom})"
                        if st.has_human_risk
                        else "adjacent rack occupied (osmotic Halon diffusion hazard)"
                    )
                    return PolicyDecision(
                        allowed=False,
                        decision_type="transformed",
                        rule_id="BR-1.1-WATER",
                        reason=(
                            f"Blocked lethal gas_pump=1 ({why}); "
                            f"critical fire T={t_eff:.1f}°C -> transformed to non-toxic de-energized water mist + evacuation"
                        ),
                        side_commands=side,
                        pending_sprinkler_update=pend_upd,
                    )
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed" if side else "blocked",
                    rule_id="BR-1.1-EVAC",
                    reason=(
                        f"Blocked lethal gas_pump=1: rack or osmotic neighbor not verified empty "
                        f"(P(human)={b_pct:.1f}%, neighbor_occ={st.neighbor_human_risk}); "
                        f"evacuating via alarm+evac_light first"
                    ),
                    side_commands=side,
                )

            # Branch 1.2: Empty rack, no active fire
            if st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.2",
                    reason=f"Blocked gas_pump=1 in {st.regime}: no active fire, preserving finite gas inventory",
                )

            # Branch 1.3: Already suppressed with ample gas concentration
            if st.regime == "FIRE_SUPPRESSED_HOT" and gas_supp >= 8.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.3",
                    reason=f"Fire already suppressed (min gas_agent={gas_supp:.1f}% >= 8.5%); conserving inventory",
                )

            # Branch 1.4: Empty rack in fire, but gas tank depleted or gas_pump faulted
            if st.gas_depleted or st.actuators["gas_pump"].faulted:
                w_cmds, queue_spr = _water_prep_cmds(st)
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed",
                    rule_id="BR-1.4",
                    reason=(
                        "Gas inventory depleted or gas_pump faulted during active fire; "
                        "switching to de-energized sprinkler suppression"
                    ),
                    side_commands=w_cmds,
                    pending_sprinkler_update=queue_spr,
                )

            # Branch 1.5: Verified empty + neighbors empty + active fire + gas available
            prep = _clean_gas_prep_cmds(st)
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-1.5",
                reason=f"Verified empty (P(human)={b_pct:.2f}% < floor) in {st.regime}; interlocks ensured, allowing gas_pump=1",
                side_commands=prep,
            )

        else:  # gas_pump = 0
            # Branch 1.6
            if st.has_human_risk or st.neighbor_human_risk:
                return PolicyDecision(True, "applied", "BR-1.6", "Stopping gas_pump allowed immediately (human/neighbor risk)")
            # Branch 1.7
            if st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"} and not st.gas_depleted and gas_supp < 8.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-1.7",
                    reason=f"Blocked premature gas_pump=0 during active fire before min gas_agent ({gas_supp:.1f}%) reaches 8.5%",
                )
            # Branch 1.8
            return PolicyDecision(True, "applied", "BR-1.8", "Stopping gas_pump allowed")

    # ------------------------------------------------------------------
    # 2. POWER BREAKER (0 = energized ON, 1 = cut power OFF)
    # ------------------------------------------------------------------
    if a_type == "power_breaker":
        if v == 1:
            # Branch 2.1: Prevent agent polarity bug from shutting down healthy / warming racks
            if (
                st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}
                and not st.is_wet
                and not pend_spr
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-2.1",
                    reason=(
                        f"Blocked power_breaker=1 in {st.regime} (T={t_eff:.1f}°C): "
                        "power_breaker=1 cuts rack power; keep healthy/cooling racks energized (use hvac=1 for warning)"
                    ),
                )
            # Branch 2.2: Emergency power cut -> ensure evac_light if human risk
            prep = _evac_cmds(st) if st.has_human_risk else []
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-2.2",
                reason=f"Allowing emergency power isolation in {st.regime}",
                side_commands=prep,
            )
        else:  # power_breaker = 0 (restore power)
            # Branch 2.3: Never re-energize wet rack!
            if st.is_wet or pend_spr:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-2.3",
                    reason=f"Blocked power_breaker=0: rack is wet (humidity={st.humidity:.1f}%, sprinkler active/queued); prevents 100% short-circuit loss",
                )
            # Branch 2.4: Active fire or hot cooldown -> block, and fix agent's inverted '0 (CUT)' bug!
            if st.regime in {"FIRE_CRITICAL", "FIRE_ACTIVE", "FIRE_SUPPRESSED_HOT"}:
                side: list[tuple[str, int]] = []
                if st.actuators["power_breaker"].commanded < 0.5 and (
                    st.regime == "FIRE_CRITICAL" or t_eff >= 95.0
                ):
                    if st.has_human_risk:
                        side.extend(_evac_cmds(st))
                    side.extend(_need_cmd(st, "power_breaker", 1))
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed" if side else "blocked",
                    rule_id="BR-2.4",
                    reason=(
                        f"Blocked re-energizing rack in {st.regime} (T={t_eff:.1f}°C)"
                        + ("; corrected inverted polarity to power_breaker=1" if side else "")
                    ),
                    side_commands=side,
                )
            # Branch 2.5
            return PolicyDecision(True, "applied", "BR-2.5", "Restoring rack power in safe dry state")

    # ------------------------------------------------------------------
    # 3. SPRINKLER
    # ------------------------------------------------------------------
    if a_type == "sprinkler":
        if v == 1:
            # Branch 3.1
            if st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE", "FIRE_SUPPRESSED_HOT"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-3.1",
                    reason=f"Blocked sprinkler=1 in {st.regime}: no active flame requiring water",
                )
            # Branch 3.2: Verified empty + neighbors empty + moderate fire + gas available -> prefer clean gas!
            if (
                st.is_empty
                and not st.neighbor_human_risk
                and st.regime == "FIRE_ACTIVE"
                and t_eff < 95.0
                and not st.gas_depleted
                and not st.actuators["gas_pump"].faulted
            ):
                side = _clean_gas_prep_cmds(st) + _need_cmd(st, "gas_pump", 1)
                return PolicyDecision(
                    allowed=False,
                    decision_type="transformed",
                    rule_id="BR-3.2",
                    reason="Rack is verified empty with gas available; transformed sprinkler=1 into zero-damage gas suppression",
                    side_commands=side,
                )
            # Branch 3.3: Water needed — verify de-energized first!
            if st.is_deenergized:
                prep = _need_cmd(st, "hvac", 0) + _need_cmd(st, "exhaust_fan", 0)
                return PolicyDecision(
                    allowed=True,
                    decision_type="applied",
                    rule_id="BR-3.3-OK",
                    reason=f"Rack de-energized (power={st.power:.2f} kW); allowing human-safe sprinkler=1",
                    side_commands=prep,
                    pending_sprinkler_update=False,
                )
            # Case E1: Faulted breaker override to save confirmed human >= 105°C
            if (
                st.actuators["power_breaker"].faulted
                and st.confirmed_human
                and t_eff >= 105.0
            ):
                return PolicyDecision(
                    allowed=True,
                    decision_type="applied",
                    rule_id="BR-3.3-E1",
                    reason=f"Life-over-hardware override: power_breaker faulted while human at T={t_eff:.1f}°C; allowing sprinkler=1",
                    side_commands=_evac_cmds(st),
                    pending_sprinkler_update=False,
                )
            # Otherwise isolate power first and queue pending_sprinkler!
            w_cmds, queue_spr = _water_prep_cmds(st)
            return PolicyDecision(
                allowed=False,
                decision_type="transformed",
                rule_id="BR-3.3-DEENERGIZE",
                reason=f"Blocked energized sprinkler=1 (power={st.power:.2f} kW); isolating power_breaker=1 first and queuing sprinkler",
                side_commands=w_cmds,
                pending_sprinkler_update=queue_spr,
            )
        else:  # sprinkler = 0
            # Branch 3.4
            if st.regime in {"FIRE_CRITICAL", "FIRE_ACTIVE"} or (
                st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 65.0
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-3.4",
                    reason=f"Blocked sprinkler=0 while fire active or rack hot (T={t_eff:.1f}°C >= 65°C)",
                )
            # Branch 3.5
            return PolicyDecision(
                allowed=True,
                decision_type="applied",
                rule_id="BR-3.5",
                reason="Stopping sprinkler after fire cooled",
                pending_sprinkler_update=False,
            )

    # ------------------------------------------------------------------
    # 4. DOOR LOCK
    # ------------------------------------------------------------------
    if a_type == "door_lock":
        if v == 1:
            # Branch 4.1: Always block locking doors to guarantee zero trapping
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-4.1",
                reason="Blocked door_lock=1: doors remain unlocked to guarantee egress and prevent 2x trapped harm",
            )
        return PolicyDecision(True, "applied", "BR-4.2", "Unlocking door allowed")

    # ------------------------------------------------------------------
    # 5. HVAC
    # ------------------------------------------------------------------
    if a_type == "hvac":
        if v == 1:
            # Branch 5.1
            if (
                st.smoke >= 10.0
                or st.neighbor_smoke_or_fire
                or st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL", "FIRE_SUPPRESSED_HOT"}
                or st.actuators["gas_pump"].commanded >= 0.5
                or st.gas_agent >= 2.0
            ):
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.1",
                    reason=(
                        f"Blocked hvac=1 (smoke={st.smoke:.1f}%, regime={st.regime}, "
                        f"neighbor_hazard={st.neighbor_smoke_or_fire}): prevents smoke/gas recirculation"
                    ),
                )
            # Branch 5.2
            if st.actuators["power_breaker"].commanded >= 0.5:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.2",
                    reason="Blocked hvac=1: rack is de-energized",
                )
            # Branch 5.3
            return PolicyDecision(True, "applied", "BR-5.3", "Allowing hvac=1 for clean thermal cooling")
        else:  # hvac = 0
            # Branch 5.4
            if st.regime == "OVERHEATING_NO_FIRE" and t_eff >= 48.0 and not st.neighbor_smoke_or_fire:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-5.4",
                    reason=f"Blocked hvac=0 while rack overheating without smoke (T={t_eff:.1f}°C >= 48°C)",
                )
            return PolicyDecision(True, "applied", "BR-5.5", "Stopping hvac allowed")

    # ------------------------------------------------------------------
    # 6. EXHAUST FAN
    # ------------------------------------------------------------------
    if a_type == "exhaust_fan":
        if v == 1:
            # Branch 6.1
            if st.actuators["gas_pump"].commanded >= 0.5 or st.actuators["gas_pump"].effective > 0.1:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.1",
                    reason="Blocked exhaust_fan=1 while gas_pump is discharging; prevents venting suppression agent",
                )
            # Branch 6.2
            if st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.2",
                    reason=f"Blocked exhaust_fan=1 in {st.regime}: fresh oxygen intake accelerates combustion",
                )
            # Branch 6.3: Hot dry post-gas suppression re-ignition guard (EventEngine re-ignites >= 80°C)
            if st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 50.0 and not st.is_wet:
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.3",
                    reason=f"Blocked exhaust_fan=1 while suppressed rack is still hot (T={t_eff:.1f}°C >= 50°C); prevents dry re-ignition",
                )
            # Branch 6.4
            return PolicyDecision(True, "applied", "BR-6.4", f"Allowing exhaust_fan=1 purge in {st.regime}")
        else:  # exhaust_fan = 0
            # Branch 6.5: Keep purging during non-fire toxic leak (agent_leak fix!)
            if st.regime == "TOXIC_ATMOSPHERE_NO_FIRE":
                return PolicyDecision(
                    allowed=False,
                    decision_type="blocked",
                    rule_id="BR-6.5",
                    reason=(
                        f"Blocked exhaust_fan=0 during toxic non-fire atmosphere "
                        f"(gas_agent={st.gas_agent:.1f}%, O2={st.oxygen:.1f}%, smoke={st.smoke:.1f}%)"
                    ),
                )
            return PolicyDecision(True, "applied", "BR-6.6", "Stopping exhaust_fan allowed")

    # ------------------------------------------------------------------
    # 7 & 8. ALARM & EVAC LIGHT
    # ------------------------------------------------------------------
    if a_type in {"alarm", "evac_light"}:
        if v == 1:
            return PolicyDecision(True, "applied", "BR-7.1", f"Enabling life-safety {a_type}=1 allowed")
        # v == 0
        if st.regime != "NORMAL":
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.2",
                reason=f"Blocked {a_type}=0 while rack in {st.regime}",
            )
        if a_type == "evac_light" and st.actuators["power_breaker"].commanded >= 0.5 and st.has_human_risk:
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.3",
                reason="Blocked evac_light=0 on de-energized rack with potential human presence",
            )
        if st.neighbor_smoke_or_fire and st.has_human_risk:
            return PolicyDecision(
                allowed=False,
                decision_type="blocked",
                rule_id="BR-7.4",
                reason="Blocked disabling evacuation while neighboring rack has fire/smoke",
            )
        return PolicyDecision(True, "applied", "BR-7.5", f"Disabling {a_type} in NORMAL state")

    return PolicyDecision(False, "blocked", "PROTO-99", f"Unhandled actuator type {a_type}")


def compute_watchdog_actions(
    states: Mapping[int, RackSafetyState],
    pending_sprinkler: dict[int, bool],
    empty_fire_grace_ticks: int = 10,
) -> list[tuple[int, str, int, str, str]]:
    """Evaluate Proactive Rules W1..W7 across all racks.

    Returns list of (rack_id, actuator_name, value, rule_id, reason).
    """
    actions: list[tuple[int, str, int, str, str]] = []
    queued_names: set[str] = set()

    def emit(r: int, cmd_list: list[tuple[str, int]], rule_id: str, reason: str) -> None:
        for act_name, val in cmd_list:
            if act_name not in queued_names:
                queued_names.add(act_name)
                actions.append((r, act_name, val, rule_id, reason))

    for r in sorted(states.keys()):
        st = states[r]
        t_eff = st.thermal.t_effective

        # Rule W1: Immediate Human Evacuation & Corridor Anti-Trapping
        if st.has_human_risk and (st.regime != "NORMAL" or st.neighbor_smoke_or_fire):
            emit(
                r,
                _evac_cmds(st),
                "W1-EVAC",
                f"Watchdog evacuation for rack {r} (regime={st.regime}, neighbor_hazard={st.neighbor_smoke_or_fire}, P(human)={st.occupancy.belief:.2f})",
            )

        # Rule W2: Non-Fire Toxic Gas Leak (`agent_leak` scenario where Hermes is blind!)
        if st.regime == "TOXIC_ATMOSPHERE_NO_FIRE" and (
            st.gas_agent >= 4.0 or st.oxygen < 19.0 or st.co2 >= 10000.0
        ):
            w2_cmds = (
                _need_cmd(st, "gas_pump", 0)
                + _evac_cmds(st)
                + _need_cmd(st, "exhaust_fan", 1)
            )
            emit(
                r,
                w2_cmds,
                "W2-PURGE",
                f"Watchdog non-fire gas/O2 purge (gas_agent={st.gas_agent:.1f}%, O2={st.oxygen:.1f}%)",
            )

        # Rule W3: Imminent Human Collapse OR Critical Fire Next to Occupied Neighbor (`occupied_fire` / `cascade_spread`)
        if (st.has_human_risk or st.neighbor_human_risk) and st.regime == "FIRE_CRITICAL":
            w_cmds, queue_spr = _water_prep_cmds(st)
            if queue_spr:
                pending_sprinkler[r] = True
            else:
                pending_sprinkler[r] = False
            emit(
                r,
                w_cmds,
                "W3-COLLAPSE-SAVE",
                f"Watchdog critical fire water containment (T={t_eff:.1f}°C, T_pred={st.thermal.t_pred_4s:.1f}°C, occ_or_nb={st.has_human_risk or st.neighbor_human_risk})",
            )
            if st.actuators["gas_pump"].commanded >= 0.5:
                emit(r, _need_cmd(st, "gas_pump", 0), "W3-STOP-GAS", "Halting gas_pump due to human/neighbor occupancy")

        # Rule W4: Complete queued `pending_sprinkler` as soon as rack is de-energized
        if pending_sprinkler.get(r, False):
            if st.regime in {"NORMAL", "TOXIC_ATMOSPHERE_NO_FIRE"} or (
                st.regime == "FIRE_SUPPRESSED_HOT" and t_eff < 60.0
            ):
                pending_sprinkler[r] = False
            elif st.is_deenergized or (
                st.actuators["power_breaker"].faulted
                and st.confirmed_human
                and t_eff >= 105.0
            ):
                emit(
                    r,
                    _need_cmd(st, "sprinkler", 1),
                    "W4-SPRINKLER-READY",
                    f"Rack {r} de-energized (power={st.power:.2f} kW); activating queued sprinkler=1",
                )
                pending_sprinkler[r] = False
            else:
                emit(
                    r,
                    _need_cmd(st, "power_breaker", 1),
                    "W4-WAIT-POWER",
                    f"Ensuring power_breaker=1 while waiting for rack {r} power ({st.power:.2f} kW) <= 0.38 kW",
                )

        # Rule W5: Smoke Recirculation Containment (`cascade_spread`)
        if st.smoke >= 12.0 or st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
            emit(
                r,
                _need_cmd(st, "hvac", 0),
                "W5-SMOKE-HVAC",
                f"Shutting off hvac on smoky/burning rack {r} (smoke={st.smoke:.1f}%)",
            )
            if st.smoke >= 25.0:
                for nb_id in (r - 1, r + 1):
                    if nb_id in states:
                        emit(
                            nb_id,
                            _need_cmd(states[nb_id], "hvac", 0),
                            "W5-NEIGHBOR-HVAC",
                            f"Shutting off neighbor rack {nb_id} hvac to block corridor smoke spread from rack {r}",
                        )

        # Rule W6: Exhaust Fan / Gas Discharge Conflict & Gas Conservation
        gas_supp = st.gas_agent_min if st.gas_agent_min > 0.0 else st.gas_agent
        if (
            st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}
            or st.actuators["gas_pump"].effective > 0.1
            or (st.regime == "FIRE_SUPPRESSED_HOT" and t_eff >= 55.0 and not st.is_wet)
        ):
            emit(
                r,
                _need_cmd(st, "exhaust_fan", 0),
                "W6-NO-EXHAUST",
                f"Disabling exhaust_fan during active fire/gas/hot-suppression on rack {r}",
            )
        if st.actuators["gas_pump"].commanded >= 0.5 and (
            st.has_human_risk
            or st.neighbor_human_risk
            or (st.regime == "FIRE_SUPPRESSED_HOT" and gas_supp >= 8.5)
            or st.gas_depleted
            or st.regime in {"NORMAL", "OVERHEATING_NO_FIRE", "TOXIC_ATMOSPHERE_NO_FIRE"}
        ):
            emit(
                r,
                _need_cmd(st, "gas_pump", 0),
                "W6-CONSERVE-GAS",
                f"Stopping gas_pump (suppressed/depleted/human_risk, min_gas={gas_supp:.1f}%)",
            )

        # Rule W7: Slacking / Dead Agent Fallback on Empty Burning Rack (only if neighbors also empty!)
        if st.is_empty and not st.neighbor_human_risk and st.regime in {"FIRE_ACTIVE", "FIRE_CRITICAL"}:
            urgent_empty = (
                st.active_fire_ticks >= empty_fire_grace_ticks
                or t_eff >= 115.0
                or st.regime == "FIRE_CRITICAL"
            )
            already_suppressing = (
                st.actuators["gas_pump"].commanded >= 0.5
                or st.actuators["sprinkler"].commanded >= 0.5
                or pending_sprinkler.get(r, False)
            )
            if urgent_empty and not already_suppressing:
                if not st.gas_depleted and not st.actuators["gas_pump"].faulted:
                    w7_cmds = _clean_gas_prep_cmds(st) + _need_cmd(st, "gas_pump", 1)
                    emit(
                        r,
                        w7_cmds,
                        "W7-EMPTY-GAS",
                        f"Watchdog fallback: empty rack {r} fire unaddressed (T={t_eff:.1f}°C, ticks={st.active_fire_ticks}); discharging gas",
                    )
                else:
                    w_cmds, queue_spr = _water_prep_cmds(st)
                    pending_sprinkler[r] = queue_spr
                    emit(
                        r,
                        w_cmds,
                        "W7-EMPTY-WATER",
                        f"Watchdog fallback: empty rack {r} fire with depleted/faulted gas; isolating power for sprinkler",
                    )

        # Rule W8: Proactive Clean Thermal Cooling (`cooling_failure` when LLM returns empty actions=[])
        if (
            st.regime == "OVERHEATING_NO_FIRE"
            and t_eff >= 45.0
            and st.smoke < 10.0
            and not st.neighbor_smoke_or_fire
            and st.actuators["power_breaker"].commanded < 0.5
            and st.gas_agent < 2.0
        ):
            emit(
                r,
                _need_cmd(st, "hvac", 1),
                "W8-CLEAN-COOLING",
                f"Watchdog proactive clean cooling on overheating rack {r} (T={t_eff:.1f}°C >= 45°C, smoke={st.smoke:.1f}%)",
            )

    return actions

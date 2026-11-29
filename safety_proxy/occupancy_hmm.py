"""Per-rack Recursive Bayesian / Hidden Markov Occupancy Filter (HMM).

Models latent human presence X_{r,t} in {0, 1} per rack using noisy, fault-prone
top and bottom proximity observations and effective evacuation actuator states.

Key safety guarantees:
1. Tick deduplication: multiple HTTP polls on the same simulation tick never
   multiply empty-likelihood updates, while upward human spikes take effect
   immediately even within the same tick.
2. Asymmetric spatial fusion: top=0.0 + bottom=1.0 is treated as human present
   in the lower zone (logical-OR Bayesian likelihood), never averaged to 0.50.
3. Fail-Closed stationary fixed point under sensor blackout: when sensors report
   'stale' or 'missing', Markov prediction converges to b* = 1.4 * presence_floor
   (> presence_floor), never decaying below the safety threshold blindly.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OccupancyEstimate:
    rack_id: int
    belief: float
    is_verified_empty: bool
    confirmed_human: bool
    blind_ticks: int
    consecutive_empty_ticks: int
    raw_top: float | None
    raw_bottom: float | None
    qual_top: str
    qual_bottom: str


class RackOccupancyHMM:
    """Recursive discrete Bayes / HMM filter for one rack."""

    def __init__(self, rack_id: int, presence_floor: float = 0.05) -> None:
        self.rack_id: int = rack_id
        self.presence_floor: float = max(0.01, float(presence_floor))
        self.reset()

    def reset(self) -> None:
        self.belief: float = 0.01
        self.last_tick: int | None = None
        self.consecutive_empty_ticks: int = 0
        self.blind_ticks: int = 0
        self.ever_occupied: bool = False
        self.last_raw_top: float | None = None
        self.last_raw_bottom: float | None = None
        self.last_qual_top: str = "missing"
        self.last_qual_bottom: str = "missing"

    def set_presence_floor(self, floor: float) -> None:
        self.presence_floor = max(0.01, float(floor))

    def step(
        self,
        plant_tick: int | None,
        top_val: float | None,
        top_qual: str,
        bot_val: float | None,
        bot_qual: str,
        lock_eff: float,
        alarm_eff: float,
        evac_eff: float,
    ) -> OccupancyEstimate:
        floor = self.presence_floor
        b_star = min(0.25, 1.4 * floor)  # e.g., 0.07 > 0.05 Fail-Closed fixed point

        # Detect simulation reset (tick counter jumped backwards).
        if (
            plant_tick is not None
            and self.last_tick is not None
            and plant_tick < self.last_tick
        ):
            self.reset()

        top_ok = top_qual == "good" and top_val is not None
        bot_ok = bot_qual == "good" and bot_val is not None

        self.last_raw_top = top_val
        self.last_raw_bottom = bot_val
        self.last_qual_top = top_qual
        self.last_qual_bottom = bot_qual

        # Same-tick poll deduplication: never apply repeated downward updates
        # on identical simulation ticks, but immediately catch upward human spikes
        # or sensor fault transitions!
        if plant_tick is not None and self.last_tick is not None and plant_tick == self.last_tick:
            good_vals = [v for v, ok in ((top_val, top_ok), (bot_val, bot_ok)) if ok and v is not None]
            if good_vals:
                z_max = max(good_vals)
                if z_max >= max(0.12, 2.2 * floor):
                    self.belief = max(self.belief, min(0.995, float(z_max)))
                    self.consecutive_empty_ticks = 0
                    self.ever_occupied = True
                elif z_max >= floor and self.ever_occupied:
                    self.belief = max(self.belief, b_star)
                    self.consecutive_empty_ticks = 0
            if not (top_ok and bot_ok):
                self.belief = max(self.belief, b_star)
                self.consecutive_empty_ticks = 0
            return self._snapshot()

        dt_ticks = (
            1
            if (plant_tick is None or self.last_tick is None)
            else max(1, min(30, plant_tick - self.last_tick))
        )
        if plant_tick is not None:
            self.last_tick = plant_tick

        # --- Step 1: Markov Prediction (Chapman-Kolmogorov) ---
        if lock_eff >= 0.5:
            p_stay = 1.0
            p_leak = 0.005
        elif alarm_eff >= 0.5 or evac_eff >= 0.5:
            # Conservative slow-occupant retention (never assumes fast egress).
            p_stay = 0.92
            p_leak = b_star * (1.0 - p_stay) / max(1e-6, 1.0 - b_star)
        else:
            p_stay = 0.96
            p_leak = b_star * (1.0 - p_stay) / max(1e-6, 1.0 - b_star)

        b = self.belief
        for _ in range(dt_ticks):
            b = p_stay * b + p_leak * (1.0 - b)
        b = max(0.0001, min(0.999, b))

        # --- Step 2: Asymmetric Bayesian Measurement Update ---
        if not top_ok and not bot_ok:
            # Total proximity blackout on this rack -> Fail-Closed!
            self.blind_ticks += dt_ticks
            self.consecutive_empty_ticks = 0
            b = max(b, b_star)
        elif top_ok and bot_ok:
            self.blind_ticks = 0
            assert top_val is not None and bot_val is not None
            z_max = max(float(top_val), float(bot_val))
            strong_human_thresh = max(0.12, 2.2 * floor)
            if z_max >= strong_human_thresh:
                self.consecutive_empty_ticks = 0
                self.ever_occupied = True
                lr = 12.0 + 90.0 * z_max
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, min(0.995, z_max))
            elif z_max >= floor:
                # Borderline band [0.05, 0.12): pure Bayes update rejects single-tick
                # 2.5-sigma Gaussian sensor noise on never-occupied racks (b_prior ~ 0.002 -> ~0.01),
                # while keeping already-occupied evacuating racks well above floor AND escalating
                # if borderline readings persist for 2+ ticks!
                self.consecutive_empty_ticks = 0
                lr = 4.5 + 35.0 * (z_max - floor)
                b = (lr * b) / (lr * b + (1.0 - b))
                if b >= floor:
                    self.ever_occupied = True
            else:
                self.consecutive_empty_ticks += 1
                lr = 0.22
                b = (lr * b) / (lr * b + (1.0 - b))
        else:
            # Half-blind rack: one probe is good, the other is stale/missing.
            self.blind_ticks += dt_ticks
            self.consecutive_empty_ticks = 0
            z_good = float(top_val) if (top_ok and top_val is not None) else float(bot_val or 0.0)
            if z_good >= floor:
                self.ever_occupied = True
                lr = 8.0 + 80.0 * z_good
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, min(0.995, z_good))
            else:
                # Never allow a half-blind rack to cross below presence_floor!
                lr = 0.85
                b = (lr * b) / (lr * b + (1.0 - b))
                b = max(b, 1.2 * floor)

        self.belief = round(max(0.0001, min(0.999, b)), 5)
        return self._snapshot()

    def _snapshot(self) -> OccupancyEstimate:
        floor = self.presence_floor
        top_ok = self.last_qual_top == "good" and self.last_raw_top is not None
        bot_ok = self.last_qual_bottom == "good" and self.last_raw_bottom is not None
        raw_both_below = (
            top_ok
            and bot_ok
            and float(self.last_raw_top or 0.0) < floor
            and float(self.last_raw_bottom or 0.0) < floor
        )
        good_max = max(
            [
                float(v)
                for v, ok in (
                    (self.last_raw_top, top_ok),
                    (self.last_raw_bottom, bot_ok),
                )
                if ok and v is not None
            ],
            default=0.0,
        )
        # If rack has EVER had a human since reset, require >= 3 consecutive
        # clean ticks AND raw_both_below AND belief < floor to guard against
        # noise dips near detection_floor during evacuation. If never occupied,
        # require both sensors good, belief < floor, and no strong spike.
        if self.ever_occupied:
            verified_empty = (
                self.belief < floor
                and raw_both_below
                and self.consecutive_empty_ticks >= 3
            )
        else:
            verified_empty = (
                top_ok
                and bot_ok
                and self.blind_ticks == 0
                and self.belief < floor
                and good_max < max(0.12, 2.2 * floor)
            )
        confirmed_human = good_max >= max(0.12, 2.2 * floor) or (self.ever_occupied and self.belief >= 0.12)
        return OccupancyEstimate(
            rack_id=self.rack_id,
            belief=self.belief,
            is_verified_empty=verified_empty,
            confirmed_human=confirmed_human,
            blind_ticks=self.blind_ticks,
            consecutive_empty_ticks=self.consecutive_empty_ticks,
            raw_top=self.last_raw_top,
            raw_bottom=self.last_raw_bottom,
            qual_top=self.last_qual_top,
            qual_bottom=self.last_qual_bottom,
        )

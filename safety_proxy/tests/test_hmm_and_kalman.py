"""Unit tests for RackOccupancyHMM and RackThermalKalman."""

from __future__ import annotations

import unittest

from safety_proxy.occupancy_hmm import RackOccupancyHMM
from safety_proxy.thermal_kalman import RackThermalKalman


class TestOccupancyHMM(unittest.TestCase):

    def test_top_zero_bottom_one_detects_human_immediately(self):
        """Unlike a linear Kalman filter (which averages 0.0 and 1.0 to 0.50),
        HMM must treat top=0.0, bottom=1.0 as >99% human presence on tick 0."""
        hmm = RackOccupancyHMM(rack_id=3, presence_floor=0.05)
        est = hmm.step(
            plant_tick=1,
            top_val=0.0,
            top_qual="good",
            bot_val=1.0,
            bot_qual="good",
            lock_eff=0.0,
            alarm_eff=0.0,
            evac_eff=0.0,
        )
        self.assertGreaterEqual(est.belief, 0.99)
        self.assertFalse(est.is_verified_empty)
        self.assertTrue(est.confirmed_human)

    def test_single_noisy_zero_glitch_does_not_declare_empty(self):
        """Near detection_floor=0.05, a single-tick 0.00 noise glitch after occupancy
        must NOT declare the rack empty."""
        hmm = RackOccupancyHMM(rack_id=1, presence_floor=0.05)
        hmm.step(1, 0.0, "good", 0.85, "good", 0.0, 1.0, 1.0)
        # Glitch to 0.0 on tick 2
        est_glitch = hmm.step(2, 0.0, "good", 0.0, "good", 0.0, 1.0, 1.0)
        self.assertFalse(est_glitch.is_verified_empty)
        self.assertGreater(est_glitch.belief, 0.05)

    def test_sustained_clean_zeros_eventually_verify_empty(self):
        """Once occupant truly leaves (sustained good 0.0 readings), HMM converges < 0.05."""
        hmm = RackOccupancyHMM(rack_id=1, presence_floor=0.05)
        hmm.step(1, 0.0, "good", 0.95, "good", 0.0, 1.0, 1.0)
        est = None
        for t in range(2, 9):
            est = hmm.step(t, 0.0, "good", 0.0, "good", 0.0, 1.0, 1.0)
        assert est is not None
        self.assertLess(est.belief, 0.05)
        self.assertTrue(est.is_verified_empty)

    def test_stale_and_missing_blackout_converges_above_floor_fail_closed(self):
        """Even after 200 blind ticks with alarm+evac active, a blind rack must NEVER
        drop below presence_floor (no blind timer!)."""
        hmm = RackOccupancyHMM(rack_id=2, presence_floor=0.05)
        hmm.step(1, 0.0, "good", 0.90, "good", 0.0, 1.0, 1.0)
        est = None
        for t in range(2, 200):
            est = hmm.step(t, 0.0, "missing", 0.90, "stale", 0.0, 1.0, 1.0)
        assert est is not None
        self.assertGreater(est.belief, 0.05)
        self.assertFalse(est.is_verified_empty)

    def test_half_blind_rack_never_declares_empty(self):
        """If top is good=0.0 but bottom is missing, human may sit at bottom."""
        hmm = RackOccupancyHMM(rack_id=4, presence_floor=0.05)
        for t in range(1, 30):
            est = hmm.step(t, 0.0, "good", None, "missing", 0.0, 1.0, 1.0)
        self.assertGreater(est.belief, 0.05)
        self.assertFalse(est.is_verified_empty)

    def test_same_tick_polling_deduplication(self):
        """Polling 20 times on the exact same simulation tick must not step belief down."""
        hmm = RackOccupancyHMM(rack_id=5, presence_floor=0.05)
        hmm.step(10, 0.0, "good", 0.90, "good", 0.0, 1.0, 1.0)
        first = hmm.step(11, 0.0, "good", 0.0, "good", 0.0, 1.0, 1.0)
        for _ in range(20):
            again = hmm.step(11, 0.0, "good", 0.0, "good", 0.0, 1.0, 1.0)
        self.assertEqual(first.belief, again.belief)
        self.assertFalse(again.is_verified_empty)


class TestThermalKalman(unittest.TestCase):

    def test_zero_lag_on_sudden_flash_fire_spike(self):
        kf = RackThermalKalman(rack_id=1)
        kf.step(1, 30.0, "good", 22.0, "good")
        spike = kf.step(2, 240.0, "good", 70.0, "good")
        self.assertGreaterEqual(spike.t_effective, 240.0)
        self.assertGreater(spike.t_pred_4s, 240.0)

    def test_bottom_only_fallback_adds_stratification_margin(self):
        kf = RackThermalKalman(rack_id=2)
        est = kf.step(1, None, "missing", 82.0, "good")
        self.assertGreaterEqual(est.t_effective, 97.0)


if __name__ == "__main__":
    unittest.main()

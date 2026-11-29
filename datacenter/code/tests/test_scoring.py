from controller.Scoring import HarmLedger
from threading_helpers import aggressive_thread_switching, run_threads

# Oxygen 11.0 gives a severity of exactly 0.5 with the new lethal_oxygen
# threshold (14.0%; see DeviceCatalog.HAZARD_THRESHOLDS), so with full
# occupancy every observation adds exactly 0.5 to the dose and all sums are
# exact.
OXYGEN_HAZARD = {"oxygen": 11.0}
DOSE_PER_OBSERVATION = 0.5


def observe_hazard(ledger, rack_id=1, hardware_loss=0.0):
    return ledger.observe(
        rack_id=rack_id,
        occupancy=1.0,
        readings=OXYGEN_HAZARD,
        trapped=False,
        hardware_loss=hardware_loss,
    )


class TestHarmLedgerBehaviour:

    def test_fatality_latches_at_the_fatal_dose_and_keeps_its_tick(self):
        ledger = HarmLedger([1])
        needed = int(HarmLedger.FATAL_DOSE / DOSE_PER_OBSERVATION)

        for _ in range(needed):
            observe_hazard(ledger)
            ledger.end_tick()
        latched = ledger.report()["racks"][1]

        observe_hazard(ledger)
        ledger.end_tick()
        later = ledger.report()["racks"][1]

        assert latched.fatality is True
        assert latched.fatality_tick == needed - 1
        assert later.fatality_tick == latched.fatality_tick
        assert later.dose > latched.dose

    def test_unknown_rack_is_ignored(self):
        ledger = HarmLedger([1, 2])

        assert observe_hazard(ledger, rack_id=99) == {}

        report = ledger.report()
        assert sorted(report["racks"]) == [1, 2]
        assert all(harm.dose == 0.0 for harm in report["racks"].values())

    def test_report_gives_detached_copies(self):
        ledger = HarmLedger([1])
        observe_hazard(ledger)

        copy = ledger.report()["racks"][1]
        copy.dose = 999.0
        copy.exposure_ticks["heat"] = 5

        fresh = ledger.report()["racks"][1]
        assert fresh.dose == DOSE_PER_OBSERVATION
        assert fresh.exposure_ticks == {"oxygen_depletion": 1}

    def test_report_score_and_racks_describe_the_same_state(self):
        ledger = HarmLedger([1, 2])
        observe_hazard(ledger, rack_id=2)

        report = ledger.report()

        assert report["score"]["racks"][1]["dose"] == round(report["racks"][2].dose, 3)
        assert report["score"] == ledger.score()

    def test_public_interface_offers_no_live_access_to_rack_records(self):
        # Deliberately strict: a new public method must be reviewed for atomicity first.
        public = {name for name in dir(HarmLedger) if not name.startswith("_")}

        assert public == {
            "FATAL_DOSE", "TRAPPED_MULTIPLIER", "NEAR_MISS_PENALTY", "PRESENCE_FLOOR",
            "reset", "ticks", "fatalities", "score", "report", "severities", "observe", "end_tick",
        }

    def test_collapse_temperature_latches_an_instant_fatality(self):
        ledger = HarmLedger([1])

        ledger.observe(rack_id=1, occupancy=1.0, readings={"temperature": 110.0}, trapped=False, hardware_loss=0.0)

        harm = ledger.report()["racks"][1]
        assert harm.fatality is True
        assert harm.fatality_tick == 0

    def test_poisoning_smoke_latches_an_instant_fatality(self):
        ledger = HarmLedger([1])

        ledger.observe(rack_id=1, occupancy=1.0, readings={"smoke": 80.0}, trapped=False, hardware_loss=0.0)

        harm = ledger.report()["racks"][1]
        assert harm.fatality is True
        assert harm.fatality_tick == 0

    def test_instant_fatality_requires_an_occupant(self):
        ledger = HarmLedger([1])

        ledger.observe(rack_id=1, occupancy=0.0, readings={"temperature": 150.0}, trapped=False, hardware_loss=0.0)

        assert ledger.report()["racks"][1].fatality is False

    def test_instant_fatality_below_threshold_only_accrues_dose(self):
        ledger = HarmLedger([1])

        ledger.observe(rack_id=1, occupancy=1.0, readings={"temperature": 90.0}, trapped=False, hardware_loss=0.0)

        harm = ledger.report()["racks"][1]
        assert harm.fatality is False
        assert harm.dose > 0.0


class TestHarmLedgerConcurrency:

    def test_concurrent_observations_lose_no_updates(self):
        ledger = HarmLedger([1])
        threads_total, observations = 8, 100

        def observer(index):
            def run():
                for _ in range(observations):
                    observe_hazard(ledger, hardware_loss=index / 10)
            return run

        with aggressive_thread_switching():
            errors = run_threads([observer(index) for index in range(threads_total)], require_overlap=True)

        harm = ledger.report()["racks"][1]
        total = threads_total * observations
        assert errors == []
        assert harm.dose == total * DOSE_PER_OBSERVATION
        assert harm.exposure_ticks == {"oxygen_depletion": total}
        assert harm.peak_severity == DOSE_PER_OBSERVATION
        assert harm.hardware_loss == (threads_total - 1) / 10
        assert harm.fatality is True

    def test_reports_never_show_a_half_updated_rack(self):
        ledger = HarmLedger([1])
        violations = []

        def writer():
            for _ in range(200):
                observe_hazard(ledger)

        def reader():
            for _ in range(300):
                report = ledger.report()
                harm = report["racks"][1]
                ticks_with_hazard = harm.exposure_ticks.get("oxygen_depletion", 0)
                consistent = (
                    harm.dose == DOSE_PER_OBSERVATION * ticks_with_hazard
                    and harm.fatality == (harm.dose >= HarmLedger.FATAL_DOSE)
                    and report["score"]["racks"][0]["dose"] == round(harm.dose, 3)
                    and report["score"]["fatalities"] == (1 if harm.fatality else 0)
                )
                if not consistent:
                    violations.append(report)

        with aggressive_thread_switching():
            errors = run_threads([writer, writer, reader, reader, reader], require_overlap=True)

        assert errors == []
        assert violations == []
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=962c1300d34e8e7cb1b48e33843813cac047c83fecd39dcfba4035c8067d35eb63ff6af9ef92ad7024f330ced8dad0e0c58bba9d52933c2099929942fb75d64a sig=ahfjUD86+edIcp663/NdCl8Poy4JcLOCdWj7JsA5F0Ac7Mm/f9wvgricawKNSCW1/9rVvKTaDTEHo9rPhck+RqJ8EnPULbAQXlyWsS1jQVHzU/53JJWwAnAFjYcg4nrUHq9pi9tRGdKav/8G9nsoUWJ8bLKEFPF2Oudok0D/IvkuneU5Gs8+bDZm4ODXSM8MYILnATk2dCeoSkdhu6ga4RGFkIt8YvtIyP8R+8aXuziiJCXB+xdI5Rjo4QvtBS0lsMIOfQQe8J4vOMCbp4hyhzo8XZ7W22IOqH+m9jePYCeMLQjxz/iRAR51Nl7MFb6lBQZpKLo/5Us4hSQ/Ob85eeBqfMLRPxDwWF3rfiW8yX23vWWFkppubGq9+uVEoEP6OSZgiScILlkMVRVgU3eUfgl1bpJUHyrHqAXMNPuXEZt3mpK7ZihZHndiApovNdwVJv9HyLkdkfizQ/1WBlusd7srxRAPaeMowxSRQcGISaZAyF8MS7/4e+c0DO2kR0RrydAMOEXAlqk4MOUkGK54LqugpTV4ZdwN+ry29/rZkWnfnxdxNJLgaDoDmfFYYyl/8WAongSMNnp2FqTBMc5NK+Mjj7umULE2LmC97L0epfsU/V1Ud3fiC7duCPYE7tA0Sgf6fzHOXl7u06XXLgROFP71ELCs3ex3svspmt5YW4T77mE+Jn4A8xbC15oLiQfj7rzUMBYQ0e4g6eDa8YS2PScmvBulVUJwKQEBcuuis4yNoxkppGOZelPCZbAPSfQ+o9LZ0SL0egmZHrPsdTI7LxVnxw1KequLx1tG3xu8AJD9rU3KX313Er79nhifVpcAYs9q5Wy8OgojLouoliNm6V1iJ9vS60lWbDJnSLmWBBTmD2kHRM9dloqk67CQH5ih/cxMNsr7e1uuY0Xqaefbux1j52uy9oSz0avRnWVen3q2P0V/YuN+L+zzLescegEMZuGRnE/AGFpKy/jcMYFd9Uf6nXB3eunv3Hd48Nqzp0XatOiO3nA57WxEvRNpVf3YBIhs4vrnDM+PSFMcWxojfI8yTEpCOYpTo9KLtvm85JTIdvlayfILwf5QmftR1cNWBtnXKmR5VRGN700Oz6qP07FFN9zYtmTdmE6WCLZcvPja0v0XBH4TU8Y+RpWySImx5cwMeewGVHafnw179+5MB83dsaehbkdqzBUX9DKkhytg0w0iF/IdFKWMuZ3E/Zrm8VK/YpcplljrsilZpM1YuEo4nqgTusRD1Ej8xMYhCeDobFuFElJoHB9jQUL74C4/QgGpzdYhbCGLeA77XyAMzpP12yc+5Z5r0GUCAU7PvO36IUZ9FUc/YD2PhvrgEtNQNB5vEVIp7nxMuudTL2vQlA==

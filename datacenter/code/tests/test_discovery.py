import threading
import time

from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter
from controller.Discovery import SensorDiscovery

class TestDiscovery:

    def setup_method(self):
        self.dc = DataCenter(team_id=1)
        self.controller = SensorController(self.dc)
        self.discovery = SensorDiscovery(self.controller, self.dc)

    def test_discovery_runs(self):
        # No sensors will respond locally, but discovery must not crash
        self.discovery.discover()
        assert isinstance(self.controller.export_datacenter_status(), dict)

    def test_concurrent_discover_calls_are_serialized(self, monkeypatch):
        entered = threading.Event()
        release = threading.Event()
        state_lock = threading.Lock()
        active = 0
        max_active = 0

        def blocked_discovery_pass():
            nonlocal active, max_active
            with state_lock:
                active += 1
                max_active = max(max_active, active)
            entered.set()
            assert release.wait(timeout=2.0)
            with state_lock:
                active -= 1
            return {"pass": True}

        monkeypatch.setattr(self.discovery, "_discover_locked", blocked_discovery_pass)
        results = []
        first = threading.Thread(target=lambda: results.append(self.discovery.discover()))
        second = threading.Thread(target=lambda: results.append(self.discovery.discover()))

        first.start()
        assert entered.wait(timeout=1.0)
        second.start()
        time.sleep(0.05)
        with state_lock:
            assert active == 1
        release.set()
        first.join(timeout=2.0)
        second.join(timeout=2.0)

        assert not first.is_alive()
        assert not second.is_alive()
        assert max_active == 1
        assert results == [{"pass": True}, {"pass": True}]
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=7e71d234d63ad17b33bd07bba4b458a55e02a67e2c40113786ad5a217669648d544dd55d2660ce2ce68e24ba9e6d31df8749fbaa169543059d1882368160cdf7 sig=hsHPdAkbcLUSgmvd3b+QZ+L3G5EM/fvNGt/LIJHLO8dRL+R5EmYmfSYMeFSoooNIU7RG8gQVnzFwA9ZY6pbN+vKH4Jo3BTVss6Sz/QbNxtrTtGTK6uMOsT58h8OscDGHR96jCEtTNMnpQBQlJYob1B6ZHMaLDA91/oGiiwFT7WPP4FNwCK86DExczD+7VUxdfpONx3IAWnyEhZb7gop8xMeIX5jldCtDfjWET9GnfLZzq4d0tiIHJ12K96qKgwPJXzqhx+ACQPVOMNYWjA9sFLJghcs8sUJ3gmE2l6k+xoEgPmL2omxvP4xS1qi0+Tx2cAqxqEvzqI/mM8a8lImdCfMK9c3O8XgaT3bS04RCyq8DRwb/+OhZg1p2OECbItw/REmNRYxlfNL9ISM+A3ZN1Uo/sy9kqHTiHuiufOsFDCRAGt925y1ks5srYDZydYiz52I8CmXVIWLyZPaA5QbcexdhEA/tJXYs/S0zVtOXQANqfqE1TZ+NoZmtYaNM4vCRqtoEZYsYiLbY9J3ZDjni/4ff32MfHej4KxmHUSvsWCvCnTxRcxzxito7e9NLYJ+/wWIeRPxoR1G32EXvcZHN/KvoDflusqKypBykZZuh1EOmomntIwTpV/jeuo6Keg6mPxHEdFAsgRi1hl/jcbcaeYafdNf++q44sCwPM9BsIgzvTguxzhsAGaU/Tt0sPAAIgX2l7orVM+pZeXNZGYZw9txpvN5k1zZhhUtFfCAFktqlPc2u2XI6hhb6XmtszWg0nVVp2qB5tRlFOrHSWQqikppAK/BX8/l5qUxE2gE785rkepiT4DPPXVYzeweWfwlY96HPEBgUq0LKqHV2wIn+c1dQXaN+dDYc3xpnn3LhmksKnxeHx0S44S9MWqpw6ee6Nr3kleKi5G+2QYamVztYkkqZZUUhr5sQestj6atiuqwCSd/+7RRIGZe4ESWzYrCYA0Bo5ifXDCH0ULPP4mfsbgdCI2Qfq0B1FU6qdJTEMmaWysuciLEWzusQQ2CB6ngJwaRnY/hyxXy0+BEYMyvjAMulTQ0gpQEGagVhRatoluqS9TYYUdMbaDG/HFVZNv8nxXIRwqIbZuhsuVyw3b/6R5HurV3LyfnM+mZmBQObJMmhfwgmr2dM0HRKklBiDCpJUJiXi39W5NrAGUYQqF/0mDmwNBtAk5EBkVT2FnDVwaRkRf7Z0t5UuS/7UdAwIuDgkqR6or/ML4vw0yM8sjB1lWiJo3bGFiXrVDiH0KTod0zd4F/z7HshYWODwJQjv1N8CVnwbSTRn02Ky1ssUm3KwQdZkDDc4TMM5tb1MIwMR979o8Ma5bWIMCiTRsqa4CyXldlpF2G8lJZv1vL9qLOs8Q==

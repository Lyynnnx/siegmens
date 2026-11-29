import os
import threading
import time

import pytest

from controller.DataCenterModel import DataCenter
from controller.MerkleTree import SensorMerkleTree
from controller.SimulationEngine import SimulationEngine
from controller.Controller import SensorController
from threading_helpers import aggressive_thread_switching, run_threads


def _payload(name, version):
    return {"sensor": name, "value": float(version), "version": version}


class TestSensorMerkleTree:

    def test_root_changes_on_leaf_update(self):
        tree = SensorMerkleTree()
        tree.set_leaf("rack1-top-temperature", {"sensor": "rack1-top-temperature", "value": 15.0, "version": 1})
        root1 = tree.root()

        tree.set_leaf("rack1-top-temperature", {"sensor": "rack1-top-temperature", "value": 50.0, "version": 2})
        root2 = tree.root()

        assert root1 != root2

    def test_inclusion_proof_roundtrip(self):
        tree = SensorMerkleTree()
        payload_a = {"sensor": "rack1-top-temperature", "value": 15.0, "version": 1}
        payload_b = {"sensor": "rack1-top-smoke", "value": 5.0, "version": 2}
        tree.set_leaf("rack1-top-temperature", payload_a)
        tree.set_leaf("rack1-top-smoke", payload_b)

        inclusion = tree.inclusion_proof("rack1-top-temperature")
        assert inclusion is not None
        assert inclusion["root"] == tree.root()
        assert SensorMerkleTree.verify_proof(inclusion["leaf_hash"], inclusion["steps"], inclusion["root"])


class TestSensorMerkleTreeConcurrency:

    def test_concurrent_writers_give_the_same_root_as_sequential_writes(self):
        key_sets = [[f"t{t}-k{i:02d}" for i in range(25)] for t in range(8)]
        tree = SensorMerkleTree()

        def writer(names):
            def run():
                for version in (1, 2, 3):
                    for name in names:
                        tree.set_leaf(name, _payload(name, version))
            return run

        with aggressive_thread_switching():
            errors = run_threads([writer(names) for names in key_sets], require_overlap=True)

        reference = SensorMerkleTree()
        for names in key_sets:
            for name in names:
                reference.set_leaf(name, _payload(name, 3))

        assert errors == []
        assert tree.snapshot()["leaf_count"] == 200
        assert tree.root() == reference.root()

    def test_inclusion_proofs_verify_while_other_threads_write(self):
        tree = SensorMerkleTree()
        tree.set_leaf("anchor", _payload("anchor", 0))
        done = threading.Event()
        failures = []

        def writer():
            try:
                for i in range(150):
                    name = f"k{i:03d}"
                    tree.set_leaf(name, _payload(name, 1))
                    tree.set_leaf("anchor", _payload("anchor", i + 1))
            finally:
                done.set()

        def reader():
            while True:
                proof = tree.inclusion_proof("anchor")
                if proof is None or not SensorMerkleTree.verify_proof(
                    proof["leaf_hash"], proof["steps"], proof["root"]
                ):
                    failures.append(proof)
                if done.is_set():
                    return

        with aggressive_thread_switching():
            errors = run_threads([writer, reader, reader, reader], require_overlap=True)

        assert errors == []
        assert failures == []

    def test_snapshot_pairs_a_root_with_its_own_leaf_count(self):
        names = [f"k{i:03d}" for i in range(120)]
        reference = SensorMerkleTree()
        expected_roots = {0: reference.root()}
        for count, name in enumerate(names, start=1):
            reference.set_leaf(name, _payload(name, 1))
            expected_roots[count] = reference.root()

        tree = SensorMerkleTree()
        done = threading.Event()
        mismatches = []

        def writer():
            try:
                for name in names:
                    tree.set_leaf(name, _payload(name, 1))
            finally:
                done.set()

        def reader():
            while True:
                snapshot = tree.snapshot()
                if snapshot["root"] != expected_roots[snapshot["leaf_count"]]:
                    mismatches.append(snapshot)
                if done.is_set():
                    return

        with aggressive_thread_switching():
            errors = run_threads([writer, reader, reader, reader], require_overlap=True)

        assert errors == []
        assert mismatches == []

    def test_unserializable_payload_leaves_the_tree_unchanged(self):
        tree = SensorMerkleTree()
        tree.set_leaf("a", _payload("a", 1))
        before = tree.snapshot()

        with pytest.raises(TypeError):
            tree.set_leaf("b", {"bad": object()})

        assert tree.snapshot() == before
        assert tree.inclusion_proof("b") is None

    def test_inclusion_proof_for_an_unknown_name_is_none(self):
        assert SensorMerkleTree().inclusion_proof("missing") is None

    def test_public_interface_offers_no_separate_getters_for_related_values(self):
        # Deliberately strict: a new public method must be reviewed for atomicity first.
        public = {name for name in dir(SensorMerkleTree) if not name.startswith("_")}

        assert public == {
            "root", "snapshot", "inclusion_proof", "set_leaf", "hash_sensor_payload", "verify_proof",
        }


class TestSimulationEngine:

    def test_propagates_to_neighbors(self):
        dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        engine = SimulationEngine(dc)
        state = {
            "rack1-top-temperature": 15.0,
            "rack2-top-temperature": 15.0,
            "rack1-bottom-temperature": 15.0,
        }

        updates = engine.propagate_update(engine.new_plant_state(42), "rack1-top-temperature", 100.0, state)
        assert "rack1-top-temperature" in updates
        assert updates["rack1-top-temperature"] == 100.0
        assert updates["rack2-top-temperature"] > 15.0

    def test_realism_profiles_adjust_latency(self):
        dc = DataCenter(team_id=1, racks=1, servers_per_rack=1)
        conservative = SimulationEngine(dc, profile="conservative")
        realistic = SimulationEngine(dc, profile="realistic")
        harsh = SimulationEngine(dc, profile="harsh")

        sensor_name = "rack1-top-oxygen"
        assert conservative.sensor_latency_steps(sensor_name) <= realistic.sensor_latency_steps(sensor_name)
        assert harsh.sensor_latency_steps(sensor_name) >= realistic.sensor_latency_steps(sensor_name)


class TestControllerCausalUpdate:

    def test_controller_updates_state_and_merkle(self):
        dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        controller = SensorController(dc)
        controller.register_sensor("rack1-top-temperature", "temperature", "http://sensor1:5000")
        controller.register_sensor("rack2-top-temperature", "temperature", "http://sensor2:5000")

        before = controller.get_merkle_root()["merkle_root"]
        result = controller.apply_causal_update("rack1-top-temperature", 200.0, push=False)
        after = controller.get_merkle_root()["merkle_root"]

        assert "error" not in result
        assert before != after
        assert "rack1-top-temperature" in result["applied_updates"]

    def test_controller_merkle_proof(self):
        dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        controller = SensorController(dc)
        controller.register_sensor("rack1-top-temperature", "temperature", "http://sensor1:5000")
        controller.register_sensor("rack2-top-temperature", "temperature", "http://sensor2:5000")
        controller.apply_causal_update("rack1-top-temperature", 250.0, push=False)

        proof = controller.get_merkle_proof("rack1-top-temperature")
        assert "error" not in proof
        assert proof["verified"] is True

    def test_proofs_stay_valid_while_other_threads_update_the_tree(self):
        controller = SensorController(DataCenter(team_id=1, racks=2, servers_per_rack=1))
        names = ["rack1-top-temperature", "rack1-top-smoke", "rack2-top-temperature", "rack2-top-smoke"]
        for name in names:
            controller.register_sensor(name, name.split("-")[-1], "http://sensor:5000")
        errors = []

        def write(name):
            try:
                for step in range(40):
                    controller.apply_causal_update(name, 20.0 + step, push=False)
            except Exception as exc:
                errors.append(exc)

        writers = [threading.Thread(target=write, args=(name,)) for name in names]
        for writer in writers:
            writer.start()

        unverified = 0
        checks = 0
        while checks == 0 or any(writer.is_alive() for writer in writers):
            if not controller.get_merkle_proof(names[0])["verified"]:
                unverified += 1
            checks += 1
            time.sleep(0)
        for writer in writers:
            writer.join()

        assert errors == []
        assert unverified == 0
        assert controller.get_merkle_proof(names[0])["verified"] is True

    def test_seeded_scenario_runner(self):
        dc = DataCenter(team_id=1, racks=2, servers_per_rack=1)
        controller = SensorController(dc)
        controller.register_sensor("rack1-top-temperature", "temperature", "http://sensor1:5000")
        controller.register_sensor("rack1-top-smoke", "smoke", "http://sensor3:5000")
        controller.register_sensor("rack1-top-oxygen", "oxygen", "http://sensor4:5000")
        controller.register_sensor("rack2-top-temperature", "temperature", "http://sensor2:5000")

        result = controller.run_scenario("early_fire", seed=7, push=False)
        assert "error" not in result
        assert result["action_count"] >= 1
        assert result["merkle_root"] == controller.get_merkle_root()["merkle_root"]

    def test_controller_reads_profile_from_env(self):
        previous = os.environ.get("SIMULATION_REALISM_PROFILE")
        os.environ["SIMULATION_REALISM_PROFILE"] = "harsh"

        try:
            dc = DataCenter(team_id=1, racks=1, servers_per_rack=1)
            controller = SensorController(dc)
            state = controller.simulation_state()
            assert state["realism_profile"] == "harsh"
        finally:
            if previous is None:
                os.environ.pop("SIMULATION_REALISM_PROFILE", None)
            else:
                os.environ["SIMULATION_REALISM_PROFILE"] = previous
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=0969a428e3d30c2414a727b2c2f7cb4b8ea9a6e096ec08afc90024c288d0e84ee7e7c4b6ec50d388e92bc60a3e8447eec97b4233472817bc1babad03aab01236 sig=kRiZr0BATHfPZWOnZqJFFLjC2NYi+D9D/Ww1g6RuUnw40HzEFUGtF43LYuqLLVJwVVjg6TK7AI/mdzsyLgO+Zc1GYxWdY1H86LW11biVf8314cUnFHTVs0UICVp4bs/oXC5WuLY3BJJnAkgWAtMEzrJX/n5mqGxsvGvds3NfI2W0xaIQlx4c4tYWjhE+35uPnVFuPgxvEl0ZuS6KdI4QrBGkWo0Sg7Oby/5fzMl+sLNTxsqWSoZBVFJnK4D6NZXhqASCD2nKXvco0+hveknMu/lebg0dz0hQJWQA+V0M7+Mi3EiOhLMHNtpPzvqfakH/VO0qmAE8wPciizQBa1RstTPvpOi7xTy8i0YKcf0GCCQXReIY9c1F2ah8MzijgKfrsOpLHl0frxZVmxIWbOzq23MYknq7B0HwAtJKFDk/tFBJ8z7Qj+rU98j+xq3rVtWqm8taAsks/yjD+2aQ13b8QlZAEQmpS8lL2bIY9UH6w66L2VxIZJvnK4v77DVYXicULh9N8LeiW7ow0o52MgVevQpoUuN6+XVT1Xju4Cpaq3hzW6EDWoPtSHSwgGRQtwBjHJueFZr8rwA78d6xis41jvFAJQKSgMKcBf6A3Gf2r99IY7K4DqUxVw75hwuCHaO2g5UyXxeB3lxwWQxZAZGbTptWOfSfHzWrkKXhJU0OQRn5Wk1YIasCOPLEnp/qVc81liLN7ks3USMb46cHQmyFvD4ZMOsGnh6qTUOm1B2hwOqSXsZ8MuQx2YTOqGAXyVnipIfkrMso/FtoW402PxgIDFVK3GXNfy2cjiJgBZGOnZFSgh7NUuKbd6TtvynysP8tR7nA3NvzUV7kmIEw3Ue18NRL2F2WoipwuCnczoPPkGrL2+zA6A+1mZAHi+w/xLTGaMG/1jrjNABcc0vgmk5ElORinsYrWM1UfNU6VOHPdH1udCLdZu06fhO89UAQM0gQWPRX+0yADzdreprUp+awxOYcx8IJJvqYOfxBLBNHTmqsuG0gULh6IZpH89D2oio3HY0eUHBov+JO1ddUDJeN8lbfnp1mwZORGVQhlsBkJFF1Ro6abvjVbPp1FCeVmROdsIILIxJA0+17Oxd7MgFjbdS1U2BfTAgC9b4mkYbmD/wbgvvCHbPpCAKcE28TrBF5qF+BFOaH8ZSrcYG13RYCr8+P0RZBL4MPq77rzDfnNp/GlT5fEPZUxpw80gcFwWsBLZnN32QPQwPjx4b4Sc7O3JfUGHyFoVW/lgX5l0D4Qo0psx7/dh4EAtI1IgxSReIsvdSp7gzWA0mOySvwA5ujXjDuDIo0th2DFbZxmiGsw03aYRVvKP8MG3rZkHoXo0v8zbpXDV7FBpaY+DMamhJf/g==

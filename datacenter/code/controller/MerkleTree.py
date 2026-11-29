"""
Merkle tree over the controller's sensor and actuator state.

The controller keeps one leaf per entity, holding its name, value and version.
The root therefore summarizes the whole state, and any single entry can be
proven with an inclusion proof. See ``SensorMerkleTree`` for the hashing rules
and the thread-safety contract.
"""

import hashlib
import json
import threading
from collections.abc import Sequence
from typing import Any, Final, Literal, TypedDict


class ProofStep(TypedDict):
    """One sibling hash on the path from a leaf to the root.

    ``side`` is the side the sibling is on. For ``"left"`` the parent hash is
    ``sha256(sibling + current)``, for ``"right"`` it is
    ``sha256(current + sibling)``, with the hashes joined as hex strings.
    """

    sibling: str
    side: Literal["left", "right"]


class InclusionProof(TypedDict):
    """A leaf hash, its proof steps and the root they were all taken from.

    ``steps`` runs from the leaf level up to the level below the root, and is
    empty for a tree with a single leaf.
    """

    leaf_hash: str
    steps: list[ProofStep]
    root: str


class TreeSnapshot(TypedDict):
    """Root hash and leaf count taken at the same moment."""

    root: str
    leaf_count: int


def _sha256(payload: str) -> str:
    """Return the SHA-256 digest of a UTF-8 string as a hex string."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# Fills the unused leaf slots and the inner nodes above them.
_EMPTY_HASH: Final[str] = _sha256("")
# Root of a tree with no leaves. It is a marker, not the hash of anything.
_EMPTY_TREE_ROOT: Final[str] = "0"


class SensorMerkleTree:
    """
    Merkle tree over sensor-state payloads.

    Leaves are keyed by sensor name and hashed from canonical JSON payloads.
    Existing leaves are updated in O(log n) hash operations; adding a new key
    rebuilds the tree once, in O(n) hash operations.

    Hashing rules, which an external verifier needs:

    - A leaf hash is the SHA-256 of the payload as canonical JSON: keys sorted,
      no whitespace. Key order in the payload does not matter.
    - An inner node is the SHA-256 of its left child's hex string followed by
      its right child's hex string, joined as text and not as raw bytes.
    - Leaves are ordered by sorted name, so adding a name can move existing
      leaves. Slots beyond the last leaf, up to the next power of two, hold
      the hash of the empty string.
    - An empty tree has the root ``"0"``. With a single leaf the root is that
      leaf's hash and its proof has no steps.

    Thread safety: thread-safe. Every public method runs under one internal
    lock, so concurrent calls are atomic and never observe a half-updated
    tree: ``set_leaf()`` rewrites several hashes, and a reader must not see
    that in between. The read API is deliberately small so that related
    values cannot be read separately: ``root()`` returns a single value,
    while ``snapshot()`` (root and leaf count) and ``inclusion_proof()`` (leaf
    hash, proof steps and root) return their values together from one lock
    acquisition. There are no separate getters for the leaf hash, the proof
    or the leaf count. Returned values are copies or immutable, so no internal
    state is shared. The lock calls nothing outside this class and
    ``hashlib``, so it cannot take part in a deadlock.
    ``hash_sensor_payload()`` and ``verify_proof()`` are pure and need no lock.

    How concurrent calls interleave. The payload is hashed before the lock is
    taken, and a reader that arrives during an update waits, so it sees the
    tree either before or after ``set_leaf()``, never in between:

    ```mermaid
    sequenceDiagram
        participant W as Writer thread
        participant R as Reader thread
        participant L as Tree lock
        participant T as Tree state

        W->>W: hash the payload (no lock held)
        W->>L: acquire
        R->>L: acquire (waits)
        W->>T: set_leaf rewrites the leaf and its ancestors
        W->>L: release
        L-->>R: granted
        R->>T: inclusion_proof reads leaf hash, steps and root
        R->>L: release
    ```

    Which call to use:

    ```mermaid
    flowchart TD
        need[What do you need?]
        need -->|store or update a leaf| set[set_leaf]
        need -->|the current root only| root[root]
        need -->|root and leaf count together| snap[snapshot]
        need -->|show that a leaf is in the tree| inc[inclusion_proof]
        inc --> ver[verify_proof with the root from the same proof]
    ```

    A proof matches only the root it was returned with. After any later
    ``set_leaf()`` the root changes, so verify against ``proof["root"]`` and
    not against a root read afterwards.

    Lock order: a caller's own lock comes first and the tree lock second. The
    tree never calls back into its callers, so the order cannot be reversed.

    Internal layout, for maintainers. The tree is a complete binary tree kept
    as a flat list in heap order, so parent and child positions are plain
    arithmetic: the root is ``_tree[1]``, the children of ``_tree[i]`` are
    ``_tree[2 * i]`` and ``_tree[2 * i + 1]``, and the leaves occupy
    ``_tree[_capacity:2 * _capacity]``. Index 0 is never used. For three
    leaves the capacity is 4:

    ```mermaid
    flowchart TD
        n1["_tree[1] root"] --> n2["_tree[2]"]
        n1 --> n3["_tree[3]"]
        n2 --> n4["_tree[4] leaf a"]
        n2 --> n5["_tree[5] leaf b"]
        n3 --> n6["_tree[6] leaf c"]
        n3 --> n7["_tree[7] unused slot"]
    ```

    Invariants. They hold whenever the lock is free and are what every
    mutation must restore before releasing it:

    - ``_keys`` is sorted and has no duplicates.
    - ``_key_to_leaf_pos[name] == _capacity + _keys.index(name)``.
    - ``len(_tree) == 2 * _capacity``, and ``_capacity`` is a power of two at
      least as large as the number of keys.
    - Every inner node is the hash of its two children. The one exception is
      the empty tree, whose single slot holds the marker root ``"0"``. With
      one leaf, that slot is both the leaf and the root.

    Locking convention. Public methods take ``_lock`` once and call only
    helpers whose name ends in ``_locked``. Those helpers never take the lock
    themselves, so calling one without holding it is a bug. Underscore fields
    are read or written only under the lock. The lock is re-entrant, so a
    public method could call another one, but none does.
    """

    def __init__(self) -> None:
        """Create an empty tree."""
        self._lock: threading.RLock = threading.RLock()  # Guards every field below.
        # Leaf names in sorted order, which fixes the leaf positions.
        self._keys: list[str] = []
        # Leaf name -> index of its leaf in ``_tree``.
        self._key_to_leaf_pos: dict[str, int] = {}
        # Number of leaf slots, a power of two. It always equals
        # ``len(_tree) // 2``; the code never reads it, it is kept for clarity.
        self._capacity: int = 1
        # Hex hashes in heap order, see "Internal layout". The initial value is
        # the empty tree: one slot holding the marker root.
        self._tree: list[str] = [_EMPTY_TREE_ROOT] * 2

    @staticmethod
    def hash_sensor_payload(payload: dict[str, Any]) -> str:
        """Return the leaf hash of a payload.

        Args:
            payload: JSON-serializable mapping, e.g. the entity name, value and
                version.

        Raises:
            TypeError: ``payload`` is not JSON-serializable.
            ValueError: ``payload`` contains a circular reference.
        """
        normalized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return _sha256(normalized)

    def root(self) -> str:
        """Return the current root hash; ``"0"`` for an empty tree.

        This is a single atomic read. To read the root together with the leaf
        count, use ``snapshot()``.
        """
        with self._lock:
            return self._root_locked()

    def snapshot(self) -> TreeSnapshot:
        """Return the root and the leaf count as they are at the same moment."""
        with self._lock:
            return {"root": self._root_locked(), "leaf_count": len(self._keys)}

    def set_leaf(self, sensor_name: str, payload: dict[str, Any]) -> None:
        """Add a leaf or replace its payload, and update the root.

        An existing name is updated in O(log n) hash operations. A new name
        rebuilds the whole tree, in O(n), because it can move existing leaves.

        Args:
            sensor_name: Name of the sensor or actuator the leaf stands for.
            payload: JSON-serializable mapping to hash into the leaf.

        Raises:
            TypeError: ``payload`` is not JSON-serializable. The tree is left
                unchanged.
            ValueError: ``payload`` contains a circular reference. The tree is
                left unchanged.
        """
        # Hashed before taking the lock: a payload that cannot be serialized
        # fails here, before the tree is touched, and the lock is held for less
        # time.
        leaf_hash = self.hash_sensor_payload(payload)
        with self._lock:
            if sensor_name not in self._key_to_leaf_pos:
                self._keys.append(sensor_name)
                self._keys.sort()
                self._rebuild_locked({sensor_name: leaf_hash})
                return

            leaf_pos = self._key_to_leaf_pos[sensor_name]
            self._tree[leaf_pos] = leaf_hash
            self._bubble_up_locked(leaf_pos)

    def inclusion_proof(self, sensor_name: str) -> InclusionProof | None:
        """Return a leaf hash, its proof and the root, all from the same moment.

        Verify the result with ``verify_proof(leaf_hash, steps, root)``, using
        the root from the same result.

        Returns ``None`` if ``sensor_name`` has no leaf.
        """
        with self._lock:
            leaf_pos = self._key_to_leaf_pos.get(sensor_name)
            if leaf_pos is None:
                return None
            return {
                "leaf_hash": self._tree[leaf_pos],
                "steps": self._proof_steps_locked(leaf_pos),
                "root": self._root_locked(),
            }

    def _root_locked(self) -> str:
        """Return the root hash. The caller holds the lock.

        The fallback is only a guard: ``_tree`` always has at least two slots.
        """
        return self._tree[1] if len(self._tree) > 1 else _EMPTY_HASH

    def _proof_steps_locked(self, leaf_pos: int) -> list[ProofStep]:
        """Return the proof steps for a leaf position. The caller holds the lock.

        Walks from the leaf up to the child level of the root, taking the
        sibling at each level.

        Args:
            leaf_pos: Index of the leaf in ``_tree``.
        """
        steps: list[ProofStep] = []
        pos = leaf_pos
        while pos > 1:
            side: Literal["left", "right"]
            if pos % 2 == 0:
                sibling_pos = pos + 1
                side = "right"
            else:
                sibling_pos = pos - 1
                side = "left"

            steps.append({
                "sibling": self._tree[sibling_pos],
                "side": side,
            })
            pos //= 2

        return steps

    @staticmethod
    def verify_proof(leaf_hash: str, proof_steps: Sequence[ProofStep], expected_root: str) -> bool:
        """Return whether a leaf hash and its proof steps lead to ``expected_root``.

        Pure and independent of any tree, so it can be called from any thread
        and on proofs received from elsewhere.

        Args:
            leaf_hash: Hash of the leaf being proven.
            proof_steps: ``ProofStep`` entries from the leaf up to the root.
            expected_root: Root hash to compare the result with.
        """
        current = leaf_hash
        for step in proof_steps:
            sibling = step["sibling"]
            if step["side"] == "left":
                current = _sha256(sibling + current)
            else:
                current = _sha256(current + sibling)
        return current == expected_root

    def _rebuild_locked(self, new_hashes: dict[str, str]) -> None:
        """Rebuild the whole tree for the current keys. The caller holds the lock.

        Call this after ``_keys`` has changed. It sizes the tree for the keys,
        reassigns every leaf position and recomputes every inner node.

        Args:
            new_hashes: Leaf hashes, by name, for keys that are new or changed.
                Every other key keeps the hash it had before the rebuild.
        """
        old_hashes: dict[str, str] = {
            name: self._tree[leaf_pos] for name, leaf_pos in self._key_to_leaf_pos.items()
        }

        leaf_total = max(1, len(self._keys))
        capacity = 1
        while capacity < leaf_total:
            capacity *= 2
        self._capacity = capacity
        self._tree = [_EMPTY_HASH] * (2 * capacity)
        self._key_to_leaf_pos = {}

        for idx, name in enumerate(self._keys):
            leaf_pos = capacity + idx
            self._key_to_leaf_pos[name] = leaf_pos

            if name in new_hashes:
                self._tree[leaf_pos] = new_hashes[name]
            else:
                # Reuse previous leaf hash when key is unchanged.
                self._tree[leaf_pos] = old_hashes.get(name, _EMPTY_HASH)

        for i in range(capacity - 1, 0, -1):
            self._tree[i] = _sha256(self._tree[2 * i] + self._tree[2 * i + 1])

    def _bubble_up_locked(self, pos: int) -> None:
        """Recompute every ancestor of a leaf, from its parent up to the root.

        The caller holds the lock.

        Args:
            pos: Index in ``_tree`` of the leaf whose hash just changed.
        """
        i = pos // 2
        while i >= 1:
            self._tree[i] = _sha256(self._tree[2 * i] + self._tree[2 * i + 1])
            i //= 2
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=ece71918d4c44aa17e2e78747b408dccdf9adee0432434c61e62ebeb906e1844b69d41eeba1068327b5cc0c872597e0ac1bf6a504b2a1e56cd40e75d22b64a78 sig=NyQbv/0D1ktMUYXgBWUwGE84FusyQFoSlIvw0UT6DoPfzwXMPgBhiwj3KH/X8y9KSs7prIXEY+qKpfYvD9EcsxDVBG9sKLvtP8QnwDJ0XwO3mHq5TNXTjLdzrz8QcnVjo5T8HeXe3BzZ9fSEym6PTEtJ+WbOqnpjXHa3wmRkG5zqkEaysUjxqqcM9eStENATo5sc8TMe4H8wDHFbHpjfHsCwXg54ck3R9wc5UUrP0hF2jU1lmKVk+pa9ixX98pNn5sEIjW7fNW35CPmsirBOp42kPDEZRzS+lQDlzBnuvsAfcjcOXb49fm3vTPuKNqXyAeuZPIQ9RExA4QuRL4Rprp/UrhSe9Td893Gq+FceJVFfyYqBZFqBF9Hqki7m2vCPPrWXdq4qmXLhi1869W6Y1EzqdstmoJijZu3Z99o3G2UmeGdFBqnSWj+MBEh4lUapN9vXjnhwa/p4vT/14ldEpHdc+5NL3WiFbLieF2IuchuPmsxyHBrIPElJFpBbPCXzI9UBEkbYMqyAQoQvZecNmE0Von1jiJoN5N2gGpHWJUGI3oZhgbyLM0eH5dZF3NJdaw5nBpRMqXmqwgQ4ZT4su1fWvAHw9P2zttYNKhh63+J1gb77572ufIbecvDSQEuGjskgOTlpUl745MFgyA6kgRynEOqZpUH27zCioxoHTtebMiPP2KUlAl/R50HYeJm6hnHsqRK4p0WiWjyWFNFCPIWcSJ6JEwt4D9DM0Ne06XCPCorMdbq8WTUAjfyTcQF7qYXEMiqISZDs15Ky8ztwM8uPxs+YpEs4q75RPFKLB4SsTnL4d88njuLXW98Ppj++N01qdYyr3mL8amYIrJCXUTw/afhZgBUT8qc3ELLa20d7Q23xgmbhMNElab5iraFfagZ1QZBJ+ylH98ZAOBQ/nJJZjWsfjVyQ3PUnfuA5xwieJSFl/06Y6DVwybi1QqT2aWA49SpvmxtPLq/ZXLRIZzv4Es2O7jPvNsUkmBPU67vkA8SwAfR4eA2JjYqyhEUWbvNdUCcvqLH/KJvrnuO7zjzkjVzn4aFPD36D5SekJ2rf7KmbWyyuXSsE9/D7rILVTsgAeiL1KejKOCFLnwV/KkKk7L1suvQrsVzOf+0t8sHULh7O18u9VMVkoMZWf4SkEoZVyGeBG1a2fyn6fp4Qz1Cd9t0aHcejNRanoGHOI/RDWrWNUPlj850iBvMmjNBExIx48p3HW1dbvvcmQpMiwdirmHiokZyhRCZYJCgHBj819w7Gnt/maT0ISyAlkVzyrzXEJK3C9F9tXfrw7knslbLHT+Zl1EfjJQZmPYYKjvTHT0/i/8B1qw0N2H0MVGHQa6Ul0RCehq2cfZT8pf6tBQ==

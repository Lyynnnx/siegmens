from sensor.BaseSensor import BaseSensor
import random

class ProximitySensor(BaseSensor):
    """
    ProximitySensor detects heat radiation from nearby objects.

    Normal operation:
        - Ambient temperature: ~15°C.
        - Heat fraction: 0–5%.

    Human presence:
        - Human body emits ~30°C.
        - Heat fraction rises to 10–20%.

    Fire:
        - Entire monitored area becomes hot.
        - Heat fraction = 100%.

    Alerts:
        - Threshold: >= 10% heat fraction indicates presence.
    """

    def __init__(self, name: str):
        super().__init__(name, threshold=1)  # 1 = movement detected
        self._ambient_temp = 15.0
        self._heat_fraction = 0.0
        self._fire_active = False
        self._human_nearby = False

    def set_human_nearby(self, active: bool):
        """Enable or disable human presence detection."""
        self._human_nearby = active

    def set_fire_mode(self, active: bool):
        """Enable or disable fire mode."""
        self._fire_active = active

    def _read_impl(self):
        """Return 1 if heat fraction >= 10%, else 0."""

        if self._fire_active:
            self._heat_fraction = 1.0
        elif self._human_nearby:
            self._heat_fraction = random.uniform(0.1, 0.2)
        else:
            self._heat_fraction = random.uniform(0.0, 0.05)

        return 1 if self._heat_fraction >= 0.1 else 0
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=d77b04c2ad04657b47efcb067739c094900ff13514152f89ffcb60c9ec67b9c36093f0893be5ed8f94e9d111b12d3f3e1116e51eb28be7331104bf9eb40cc889 sig=MpNtOCf4LcXWvds5pQMSPTUb0mgskmjAuuV9v0ZGr3709Z8mXCxuT08FKwtrDASWfv2hY4jUTgSVFJu8Q+7e5XA8gT6FFbBGK2h4dh+qHq5sCDEOnLc4b6Expzde+1sOoqXD6C5dzWhkWYKVnUVqspi01Z7lduwxvr4FwlXy9kIwP0CtF0kVItgAW6RuzA7ZFhHBmHEXxTJhCGWIGb+kIMlSUPv1AE0pyMDpD958dTbnH5qLc5D9x5d5mGjPI9m0ef2ijnXo1cE7B0nx8kGGMah6wpUlg69bx1XM5qVT048u0u+NgCkDZVmWGalb2T7P7Ai9frTBjV7+zGaqmmKYAbDPv9Hi8TGAYCJD5LA/pHxsox4i6URQeNI2lTgltfBQEp8gKjuGxqcS1v+qyUYeaV4TQdGtv3hxvRLF6hbDkWmOXGJ1fYr8EuNtsyA+cQ4mOO5q3yTpkS4pOByO29qu5VHO48j1EQ5eQQc0X+M0V9pNBfgx/nrJlB9HmPOl3krFgAMgMYVrIAHNcm4loM/SZYUBI8EY7cfMXGDGyjR5E0t35QzQD+kxNr3bW041+iOHl0Ugxex9jKIsDGelRK6/AD+FDsqskxEd/zfJnVngW49nxg1LFzPIUUZ2uHEAO+YY/QB83kFjDowBetIwZ+HQRhgp2PWK0pdkGpgeqbzaF/aLlSKmUhDQ81g4P3b1iIc875sbyoaeEpGXP2x8hu1xg2gNcqvgPAbaClcZlwZtJLvw9hiaBKYvuxaSDwNLN6SMaEPnIA7gNe0vdese/35ITRu4P9DXjahIMdnv/n/vwFAX/qhOoNUeb8RgYmSrdgVf3riGK69L1NUiOfhXXT7FdPfOvVhGYbMF6e+Gt0Wdimq6D8FH2aT7VslZZ6SYDs2g0H0wn1SFx5J1R474BxmMDLXOU3EN7E+hEipDDICGRqkg1vBh2xf5PvoFFdj831nUdqZFpOkJZYS5CXaMnEQuoiQ4J54cddZ8Zfze6M8TDo6H6zYH4v5X4fz+1+L0gQcn0W/OqmJz3gTSdmVBL2xy3er+sTbnWuQhKnz71NeDmwI6A98tok994nhGwbKXiEaMxwqt5LQRPBhPhFUTORQ9c/W2dbQvEvnLRi1LeBurJLAMb9RSnD+1xgd93Uy/kBCghn1b+uxkVTn6TzqID4tsnWgBkz0bfd9uUaPPrmooG/pxy5z82tNmm+sa4Ftt2EWmWmYAHFbyB/C0n/Tz/XvLmDYRN8iOxpwovB3ksMcI2rOdVEjOWsbtUFgP2KNjVKgRruWX7axfH7W03x+mX1delfxqUgTDI2g2K4Zf274gba9sWRzys8T1E/0BP68z80uOR69XpkV/PPc+ixndm4lfAg==

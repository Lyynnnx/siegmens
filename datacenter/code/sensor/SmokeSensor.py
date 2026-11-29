from sensor.BaseSensor import BaseSensor
import random

class SmokeSensor(BaseSensor):
    """
    SmokeSensor simulates air transparency and smoke density.

    Normal operation:
        - Air transparency between 0–10%.

    Fire simulation:
        - Smoke density rises sharply between 40–100%.

    Alerts:
        - Threshold: >= 20% indicates smoke/dust presence.
    """

    def __init__(self, name: str):
        super().__init__(name, threshold=20.0)
        self._smoke_level = random.uniform(0, 10)
        self._fire_active = False

    def set_fire_mode(self, active: bool):
        """Enable or disable fire mode."""
        self._fire_active = active

    def _read_impl(self):
        """Return the simulated smoke level."""
        if not self._fire_active:
            self._smoke_level = random.uniform(0, 10)
        else:
            self._smoke_level = random.uniform(40, 100)

        return round(self._smoke_level, 2)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=183d2fc3fe51a10f85e59f2c1b6272922b1d7cd7baedf754a57c8241ea566294e6e50cdbfd0af218c79edee772b1f32c856e4166f1f38fc216316144cb55f00b sig=Y+CVMy02ND5yq1eNMFrKfAm+jJhIop7KJgtXs6IzXc6NOYYztcCahd4X0UvTPN6HJ8A1o0A2V7frR0+Y0wbnAg3CeLE6XXDnsDTYgtcVvoQfKtAsMk3KmEuBeA8EHP+Evh4nZvr9L6fQ8A03KAuO1RckqZsvnAl+7Gg5tjzTJ+Rvz6f68aH8w0hs24lIezogjNqS8YA6CeunglpmqI6oeRj3wBpqveLYe7Wimlb9KjTxt/cmkTRG/HLT5yLipx7abZhp5bMSMTSvdaLBFYNClVeGN/Kf7eiVvvyAi0VsYeDDCKL9JIiyNgxBeNiCIRn9k4sGbyH+dCMJe/718/td73vat9KDGzK+9f6HsU+OMcRMCyjIlshOP4EPkyobtlb0xRWc2Hz8+pFA973jcGhYTO/f3kS9vGt+r9AFblTWLf1NjuHiSU5POxDN+DgDmk9Y4zpH6THbiSFLaMrl5HuRmLw6JNEM+7Rmipl20Ko/w7vSTh/xqlp64poK/768KEyqhmGmFG01UsgSzdrWmeyOFcMFx669nRg0ugoy64dTxQ2zkEd/o2t9vKdBd6Hqz9/xwmuavgkCmDj+FrzK+K32hQ9l9cLyVwNY7i035OXEFWohMxJfNWe9aEkzNBGdRorqQeZOedLlzs5qYBAcU7AP9P37ttOLx2bHUUHpXIs/BalJfkOTS4u5BoQn86XY0zffsLeYkC3/ldHh1LkjqOG80TAmratP64uMkrmv6aXXPJhCbQ4vMflS9VDsZw0DeBUhcF5HveFZa8GAmkOVVBUJd1aDjgyEZ9cTWf5UrQiV/7Nt1qaIWDhKdzjXez1Zn/JhKhiMUA7LAlyrs+Xt5fQyg3Hra2NGRHTGn4h8od/D+z1uVqY/dxMOPdnDlxSC0okQfrqCZw5SrWYY8ExQyRLdkR1wEnoiqwQ9ALh2WfoVfEGVF44oHOFOOgoLIPBvyZ2dIYMFQ/89zFYgwnzOUPziIVrwy3ufIv6Ihv9abq0uP+yQZBPy4Khj+AtV/ssEo4rpKCe7AX64tYI3ivTueSGa6qQ1p87IIogwBSZwlSAZoHLsb1E4hizihl9+OP21hyb70QjZ5eilcgFgddbHiaJHGTY2ubINUJ4ech7ocNKy+05mNI6R9O5IN+EyL/ZNYaphfh+T9KzcXYXP6JehwdLnHXzvjTbXTihSfcorx7WivrCSz/1mocPt2TKzcS4t39XjJZSPi/vl3B0YzcL8FiyQ3HKu5idD1hweDnCzyuPFKNk+DAKox4GQuVCDEN+khkMBgDl1XBR6dcjRJAGaJCH9QzrruUnBnBKrjk5wRuhMn7fKKJSQmTQTsza5nts/PxaNT3efN7v8Baa7VQlXvQdt+A==

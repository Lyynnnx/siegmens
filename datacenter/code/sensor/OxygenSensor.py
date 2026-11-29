from sensor.BaseSensor import BaseSensor
import random


class OxygenSensor(BaseSensor):
    """
    OxygenSensor simulates oxygen saturation in the air.

    Normal operation:
        - Oxygen level around 21% +- 1%.

    Fire simulation:
        - Oxygen drops to ~1% within 10 minutes.

    Halon flooding:
        - Oxygen drops to 0% within 60 seconds.

    Recovery:
        - Oxygen returns to 21% within 30 minutes.

    Alerts:
        - Threshold: <= 18% indicates dangerous oxygen depletion.
    """

    def __init__(self, name: str):
        super().__init__(name, threshold=18.0)
        self._baseline = 21.0
        self._current_o2 = random.uniform(20, 22)

        self._fire_active = False
        self._halon_active = False
        self._recovery_active = False

    def set_fire_mode(self, active: bool):
        """Enable fire mode (oxygen consumption)."""
        self._fire_active = active
        if active:
            self._halon_active = False

    def set_halon_mode(self, active: bool):
        """Enable halon flooding mode (rapid oxygen depletion)."""
        self._halon_active = active
        if active:
            self._fire_active = False

    def set_recovery(self):
        """Enable recovery mode (oxygen rising back to baseline)."""
        self._recovery_active = True

    def _read_impl(self):
        """Return the simulated oxygen saturation."""

        if self._fire_active:
            self._current_o2 -= random.uniform(2.1, 3.0)
            self._current_o2 = max(self._current_o2, 1.0)

        elif self._halon_active:
            self._current_o2 -= random.uniform(2.0, 4.0)
            self._current_o2 = max(self._current_o2, 0.0)

        elif self._recovery_active:
            self._current_o2 += random.uniform(0.1, 0.3)
            if self._current_o2 >= self._baseline:
                self._current_o2 = self._baseline
                self._recovery_active = False

        else:
            self._current_o2 = random.uniform(20, 22)

        return round(self._current_o2, 2)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=4df3b3c943b8afda4d7d6ebc10ce70b67061ab4560f255fd90534580c2cfa19d61461aae8f2d464d52d66fc15412f79c71fcca948101833636d7960d6249e65a sig=k71VhaUeXFj9i4xPtCg1lZ1nkjdc1bHBMZCAx+D3NVgHKI+k5xExGzbwTTM4CM13KpwFGLLHONdQU374rk/f6d6m40jX8qD+Wmgjtc4c3N6/mvwp4x4tNlPFMspdPiZlsRqkXFnpiWnq1+B7eF5/lunxt1kYZk7L4b88ZPaBYxP12lu+BGu1cs57GRJ/GFEpvjLyHoPavotJV3bOEJAGsxmNnzozQBgK6Og+3WY4XiJ9hJAKX3fsWMN0nXlC4IPqnMzrE/RRuxvUqzf3U4Istp/VZOayGmo2cDfSh3NsEqeHuCfBadGyBU6y5HyZT2JfAbh4szD8gBMPm03s2G+7hyPXLhsI48oe3vBxdV68bmbt50lifw9OznNMxnUFWXsA1llv8GOjsByF3EAcXp4TS3++rjKJwY1263TW3bqoURlvV4tm1sP7cDZd0tAUL9VFrlvv5ebmdVj41QyFSD6hqsJ9oUti+AYO2WfKGVRx7pfqtFk+ijSzZ9ADrLQkgOJa1zYmsdlbWol2VR0sKDyZ/HWZxedxvLbl/1qPCX3fy60FgO5DQeo26yoowPzUtMf04N/lmbL3uGFkA0Z733NxiPWsw36uKZB7ryCBVJ1Cp99ZAHd4TfoxewrqsBgFKM21ZUsusdBXPw6g7pu+o9BK9k2VNCEU7/6dhqDBg4vI96MEDHX7OD4kx5iNs7EKjO2/ugtqQaQ8JksAT71jW4mN2yVJ0wFPymM5MP+nlp2U5G4/Nch6qmtYlVpFnvgE1kqEVdroovRdvGcMpT3ZOtXFayR9LYIQlxrS6V5G0fHvV/NWb7ECe5iqerZ1BF90kQ5x2vdTcbq8i1NY2dCc3qaVowVtDb+E1cwSY9X4/SESqUYZtZiHTU3dyHKgVtQYAhsNVQgWRoBE8QrfAZkctUxCxiERw9kcHROWlnrYFJTNoH+/IK0hvoLe5iqhfqEWs+lZ0qJjVqJqgdzVC+7YgEGiQdxBAVBLm0+WOyYP4v3YaCuaZnITcTmxdqHSSHPQLIkQ8lx3flMqkYfEq3ET9ORCqJEx1HnYh2AEkzpIKTjloQxUSQlcXFg7DduL8KilApccGKDqkIDj0/VdeS09cWJLv21KivqFEe/x+jMbLCqvtgPtE87BpyDCJNhByS082Law6OB8IeIOtTm0vvKyiqYtNX2C9vbOzpiJqs5O6BlCrCm5NLupefrrRM4JkeGi65FOLqDY0tlfWboQqeB8oMr8ukkbiTy9U7oxzL+GIAaBUY60PMQRPOn/nQEF200heZcpvtMb5qDBQetpxeCxZ90Yfo9o5aMbW2b7DQK/XxlN9FDu8fWWAFxoE4+eIt9K711ZeTWGG/F+eNNVjg6LEFO6SA==

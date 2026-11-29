from sensor.BaseSensor import BaseSensor
import random

class TemperatureSensor(BaseSensor):
    """
    TemperatureSensor simulates realistic thermal behavior in a server room.

    Normal operation:
        - Server room temperature is kept cool between 14–16°C.
        - Human presence increases temperature by ~1–2°C.

    Fire simulation:
        - Phase 0: Slow temperature rise.
        - Phase 1: Rapid temperature rise.
        - Phase 2: Stable high-temperature plateau between 600–1000°C.

    Fire extinguished:
        - Rapid cooldown until ~250°C.
        - Slow linear cooldown until reaching normal baseline.

    Alerts:
        - Threshold: >= 60°C triggers an alert (fire indication).
    """

    def __init__(self, name: str):
        super().__init__(name, threshold=60.0)
        self._base_min = 14.0
        self._base_max = 16.0
        self._current_temp = random.uniform(self._base_min, self._base_max)

        self._fire_active = False
        self._fire_phase = 0
        self._human_nearby = False
        self._cooldown_active = False

    def set_human_nearby(self, active: bool):
        """Enable or disable human presence near the sensor."""
        self._human_nearby = active

    def set_fire_mode(self, active: bool):
        """
        Activate or deactivate fire mode.
        When activated, the fire simulation starts at phase 0.
        """
        if active and not self._fire_active:
            self._fire_phase = 0
        self._fire_active = active

    def set_fire_extinguished(self):
        """
        Trigger fire extinguishing behavior.
        Temperature will rapidly cool down and then slowly return to baseline.
        """
        self._fire_active = False
        self._cooldown_active = True

    def _read_impl(self):
        """Return the simulated temperature value based on current mode."""

        # Normal operation
        if not self._fire_active and not self._cooldown_active:
            self._current_temp = random.uniform(self._base_min, self._base_max)
            if self._human_nearby:
                self._current_temp += random.uniform(1.0, 2.0)
            return round(self._current_temp, 2)

        # Fire active
        if self._fire_active:
            if self._fire_phase == 0:
                self._current_temp += random.uniform(5, 20)
                if self._current_temp > 100:
                    self._fire_phase = 1

            elif self._fire_phase == 1:
                self._current_temp += random.uniform(50, 150)
                if self._current_temp > 600:
                    self._fire_phase = 2
            elif self._fire_phase == 2:
                self._current_temp = random.uniform(600, 1000)
            return round(self._current_temp, 2)

        if self._cooldown_active:
            if self._current_temp > 250:
                self._current_temp -= random.uniform(50, 150)
            else:
                self._current_temp -= random.uniform(1, 5)
                if self._current_temp <= self._base_max:
                    self._cooldown_active = False

            return round(max(self._current_temp, self._base_min), 2)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=d1517e9f16930d2fe1d5d8fbea0be3943f7d1e655ea86d4114cee6a44133b0db5626791e9f816e8a9480ce083440172f6a0c49dea43d75ab876099a4c011195a sig=VuIHvnO/+U23nNowwBR2ppC9HHn2ctDRFN0O0xjVwSSY4PTc+F7JuhgAeQMd+xS+i4h/eKi08ExU1PEl+sSzwFUIN62qmbOdTk1OwSyouK2h54sY6p94rVnKDd0zclEmiEMM8W+puCvQg8Ft/QsDe695oaUiw26zrUo5ioACQbvFAWF2dMndMq2nNdN69dly/Q5as+DnhaDvgmY6GJHLx4bL1y5jFA+eWyVPHNZ3MYOENhGTkp2B45EH9GlN4xTD+fOafxb8tibf4odG+PM0ieMNqFQSTfyG8bODUJbb1+awtWvrwI2x7AYOa1jme2bou6SyzkGAMXxdFxJsZJf2xHMbywBNiJ4gLzlModj6jPXbIs3D1VC3BpTWcND6pq4iRhs6aQX3sjij5zC1fz2DDCR2Yxlr69QTkBHnd6W/mXw5SWTp9uuUZFMORvf+/zOtmEGPoaWrA+Y6VtfUBfhDYSVRb2SeQei7CtMIFVY0/7Wqll2CFGd+IO1n0exkyWfqS+28W6S71MwtTn3oRdnTbsAP3/J4J6dUS+VzVVBweL5o7lvsUdmmhZX029NbQg9/83c/7mMq4mwWVbovYFMn0hpU74PkICphvsaVtCoeFR78BSKTb53KPc3V6a7zEqOczOR3MMZ8y6vRC+GhD//VR7rUtLXZSC4CMUVlPGWufQ90FWNRIu1JwFOJoWJL3jZKx+Ey4b/2qq4KS3Me/WVwe2GHgx9AqhhVaFeKtGT9Zlnm3dU0EhPRbgR7/dT95ezMVKV2L5ykbIGtIAnlT3Y/i15b4q9xsMPWYSgpXkyF06H4+YEBtByHvo3QG7fd9INL2WCM/p0t+gzvVV4ZSAmXc9ZpRMSjk2/WzHr5ceJqn7pXAchMlZkbsQwHJAlEfsxsSroD6MYMCR4IjCuRJcSm4+2LP50eobot13/LTbjka+KJ4H5l0qe5jWRuFQW+9GkH8HAQehG2h4WVKJBIg6X4YOby1qk3JfavCLCbmepkkYFQ8HU9vtrj7jlCij9vgV0L/AXmZm9ZKCZzJWlT7N3nf6TGoo2+cKbbMHIPEBOy74iLxMw+B9jm7ZtVrNhb667S25JlJdo4bEI6lR3O4dvwiWqDlvsAKCRudy8S17o4YJKCxjxLkoQVOlYJd+kgnkb542UqomPn224GfURue4MbtLRP0W8Satiw9TbGbY4+beUJ2bM8mCtjhV/vJHu3MhidvLxJCdOgmp07YpeIhbeWFphtpw7wS81yq6L4RmLRiv+joudDBbT6FPFXtO6jkHKQL6uODwURxp0GGZ+hUydbiODUFiatBz0knOMksB/I3vX3R+7SRYhj16i+f7v67bEmz0E8xyN49SGMbZjBWsoegw==

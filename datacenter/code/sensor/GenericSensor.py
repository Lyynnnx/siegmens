from sensor.BaseSensor import BaseSensor
from controller import DeviceCatalog

import random


class GenericSensor(BaseSensor):
    """
    Catalog-driven sensor container for measurands that have no bespoke
    behavioural model. It idles around its nominal value and is driven by the
    controller through the simulation override endpoint.
    """

    def __init__(self, name: str, sensor_type: str):
        if not DeviceCatalog.is_sensor_type(sensor_type):
            raise KeyError(sensor_type)
        spec = DeviceCatalog.SENSOR_TYPES[sensor_type]
        super().__init__(name, threshold=spec["alert_threshold"])
        self._sensor_type = sensor_type
        self._nominal = float(spec["default"])
        self._noise = float(spec["noise_sigma"])
        self._low, self._high = spec["bounds"]
        self._value = self._nominal

    def unit(self):
        return DeviceCatalog.SENSOR_TYPES[self._sensor_type]["unit"]

    def _read_impl(self):
        self._value = self._nominal + random.gauss(0.0, self._noise)
        return round(max(self._low, min(self._high, self._value)), 3)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=63f1ddeb95104ee31023c85b2a2830bfecaa99c5579a0125abf2da5156bf60354c1b2ffebf85e4e4e352b7d1ac7bb8651285ab3f3d89fc66648d302fc8845f78 sig=Tmcs4LuAvtMEs5QUpHDCaHhuQ/pL+ato1uN/Poxmv1KlUSLYCWKyoJM6isr7cmDRTjsy0rrpY0a0I92RQvDcWnkIyrpqJ7BDPRAE1dZtS2x2eLA3V0fZdj2MR1bJ7e0GNO3DBHBo4eKQG0MMQAbkJ0sPk7qUlO4skNxj/YgRyNTQQnawwz6WsF1olQP0ZqrxX5fAxQ53CZlfPYOqJBNDDMBdzy2L7rDMKrH1gwChEb/ifH5Hy0OKRu1XK4G5PVh51KCSAQ1prbze83SWG6enR0eNtMStVIRTmqgQQ1C7+iLwAmqvyuuDjPBU1Hj+lGFBBKx6WT1k1D1AKtXN3Ju3EP6lPafvlAruniVUbAhelB3fZXdbzBnmfTDzdVXaJqUB6446XpgVJiBUn/7RIl6L1LPBvTqccMUAzd3ShLevzs1Us9P4rbHgz8WVg8KuOC8s8KIjZMXFhcQcdqU5cHvKXI1b7jKwscSzzZX4xGRPsiNe1PjhT+kVJbmcWngr6C3TAPCUnWEiQ85g2oiXyWiP+RKz/sQ9Xn9V8D7dcm9JCqEFuPaXqKwwvy4A+IO2x/8WhwMMzCVW2Y4ykMszOx5iTpJiI1dP2o9VYvC8lrOMdbs0qD6Ly+9uEseKjm7rVFrLjV723s1H9GJQk0xyC8ZGO0k2hcsI0Hh4ikegVXzKiPXT+VO04wTbGdH2miogOhqEJgaZ9NaUvaKwVsCLzspggt322CemfppkRr03RXaO2mG6NLF1EXxeeDtuHGUKRV1id8JJoJZiMo0Qj6jDh3Zw3pxlCl8BHvFplT2v0t2AEVUI5YvEItNMTgUlw9gmJdRnu89KOL8IfB2BidQcHYyQG55mXr9i9YC93M1XUuUuxPlPVI7CE4PmvMQK78fxaU2lQISsBgKTs9aNHogqTVWc2552LG5VyeSce8tDRVXDQJc93VVtgvHeYMk/8WczL9PrBQMctKHzMM9ibN0pEb5L9vWtBbR7Je/j94GFt16fBiXHbFFsVkVqpzpgqDe1AO/9EJN0gHw6WwXvN35ungdVuTw1Ltig2rbA5bAbOHwtym0y7mabnZa3khixoggg2EkYfYihFTffhQSwEzv7fMt8qmhuq9qKA0O4Wb8cJsnHw9CUSEGYb8T4DYvAkU8if3+KAHoEkMe2nyx8wmDuaC4cYN8AKj/hDO/fZv851W+gQ+eUCL/GCJJgv5KNgNJ6s6S1bGUahFSohgMA5vmzndx2qWpHsbwpU8S56mbOQEGAZM5KLnEEM48P4wZfcoUxtPhtJG1NlrVOTr87GfiHlB/vLLuLlFz9pZdqEfnBj6gIO/8j0yxqN+uQT28RPsergAYEitwBroyhVJze38DgFUoUIQ==

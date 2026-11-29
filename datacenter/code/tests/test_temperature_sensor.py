from sensor.TemperatureSensor import TemperatureSensor

class TestTemperatureSensor:

    def setup_method(self):
        self.sensor = TemperatureSensor("test-temp")
        self.sensor._failure_rate = 0.0

    def test_initial_read(self):
        value = self.sensor.read()
        assert isinstance(value, float)

    def test_fire_mode(self):
        self.sensor.set_fire_mode(True)
        value = self.sensor.read()
        assert value > 18  # hottest normal reading (16 + 2 with a human); phase 0 gives at least 19

    def test_cooldown(self):
        self.sensor.set_fire_mode(True)
        self.sensor.read()
        self.sensor.set_fire_extinguished()
        value = self.sensor.read()
        assert value >= 14
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=6627e83697be123728be311962518f3859b805823b8e748b3c8e9befcc83c9eb75c3bc811c66f965542154b6b56078ef063b5c3a45861f5eb544c8cae20aa012 sig=k8jO38MXGp8tdrSSicbz7gpsaSpEvlpuEUGOO+atz5hd00yjMiMrVr1yn+MUFj6oxiax0IPnjLPfL+clUEMNYtQc3IxQGyeHelHPjBXMvvX+zhjakg3olvqk074AaaVMBKUg8P3bp9yEefQtDBbuIxjzgTXNIx4PK7m4yNQOZYh/3Xx+9Ae/3cerK2bU2k3xCQgnKIZNOJO2IOSaQc6x9xZU4DiHZeygOEogFF1uCMv6V3vtr6wGNrDMVmmlk05/vf4yUaEJl2BmQztmBrbAZ4Zi+yl5QqxG365aTGz4eW2g/Td/5YjxRTFrmdYsAv938BRg9WB5pYNYId0DZnj3W8ackiE5rZ67zX/s0otNkLW1D0/JeaKklGWIMn3XXrCrXBNwctDJT9Jrjs30ouVG9PYSavyl0r+RLdaDGWbcZtH0wqvi/ACToEAB0mjm1L9ngBG8VwirbvGXyaIQoicasonPwYME6FZvFRFjdPrhhoD1meQl7CI2ViHcNICEM5bCOTLg2zol/6J4Vakn9pCXucoom6iwsTLfGfrn5TvK9PBexmlgt47cgZGhbvkbhkVjISVB6Ziu0HJsWDETbSJWeweALnaxx8QKskdF8Gr46y80ByaGWUUq1ZqnLFo2pELQaoHTPuaj9P0JX/px3lzjMvCbFL6m3f+LmLafcrxGVTCcLyedZD1UxVXq3sPnMoBuBQ6+ifHGd+C5ZTz1J8zGbALwnmiYQpG+lATsV+39875KX8MFKqbH1kYNlNQq79aB4ibDZawYZUmXH7c/zBsOJaa8tCRxQqqBmkHHWNCO7Ysok/2PXQgwQdVrpuBkwT5jzDmWWLgQ/CP3I57vplSCmGjCEGTeDHafOR3SRnx8g0gKBEt/RW+vfFXjO6mzdSKwpYVQHnucDOtVSz3ff0+1GAgQptNfg3Gx795sJOSIChcfz/2exE9MdJvC7RUvvcYDhkRQGUjY63AGCIdmY64ocgVljriHMy1X3w9HUy0H15xqesHs2nSNokbDHVhUuyiyZ3+CkZLCTSdDfeusLKQZ5Yoh6nB34u2r/ZBSi53HyhcAoYhF4fVXqmdoJVu4yFbaonA6PNFuUBUZIIGVEJOnBiKJVwmgQkmXlW0OC3hjFfTSqkuuca2btK7PWGc+/u4v97byB3uWoM3K3CM8tQxkansP0QCgVcJ9Y50tC3Vg9p/Tj4tcdtxPMlmHzVbyKW3Vdby96orvM/FKhJmRY6QKn31nozBv5JlSOAGESOJTvtgYIz6+mw916NhQ87OVMn59Von0V+9xIupXNyukHVaqymf0vEFrpgO6vBT0CQGtZ5gavz6ndDgltIPpOgcfIwCvCoi2gsYVk7hJJz4O6oADAA==

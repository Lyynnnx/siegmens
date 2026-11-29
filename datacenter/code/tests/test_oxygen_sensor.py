from sensor.OxygenSensor import OxygenSensor

class TestOxygenSensor:

    def setup_method(self):
        self.sensor = OxygenSensor("test-o2")
        self.sensor._failure_rate = 0.0

    def test_normal(self):
        value = self.sensor.read()
        assert 20 <= value <= 22

    def test_fire(self):
        self.sensor.set_fire_mode(True)
        value = self.sensor.read()
        assert value < 20

    def test_halon(self):
        self.sensor.set_halon_mode(True)
        value = self.sensor.read()
        assert value <= 20

    def test_recovery(self):
        self.sensor.set_halon_mode(True)
        self.sensor.read()
        self.sensor.set_recovery()
        value = self.sensor.read()
        assert value <= 21
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=aea63fc2746440b5d0243706356b14c8f0c3ed9b549154bc82ae3646c9157d1918f0aeaee8f401345d02c1110511444ec95182e46ef6d75fae3a664a641f1c94 sig=BkApZGm4ClqBUoCz7UsHIfS85acrd1k/rvPeLox4gVB1pQQ3VLTq40Lk6mIranvYY1sZVjn9/zGMg0ybQRDSnrsBOpp85DWdod5SeXljFYJ6gLcLbglZ+1QuPoPPbSJFP2eaXQkJfhfjQH8QWW3eFUZldFQVQd9Aa0H3ERLEUh2xx0t+pX+kpIAXbk1U0Iwn1vZ9oGdi2J2JAKAymGubpF6VEoJeulOyoZ6L2WRXVP1DCp2sDipoDwicSOOfOebf0bdGtdMoTYQ93FbiZEx0kjU98ZFqiqZwzJVu3/Xy9PLit2DOAZLlA23gBN4JpoqsRscEfs8fHziMCSrJxpsqu/Ba5ZTzANP1a4W9SUBb/8LEYfAC/MeQa8q8IGZ9rmFRQXrPhqTeHXw9PxjcVDqvCgZPKxqhnTvHwvZHeHm92z0FVJeU1VOVbVf2w1oU7x8EO3CNIjNe1cn80pZ1JlQ+bQLTMBBwkgrHq1QqgmA0vy2zZCP2OlOb6zBc8i7h7DEAJ8XYUBVp3DN7/cUxWpNFhiKdxnC9pUeEsIBCpnWtiqX7OcUHyJpb21tzkhlc6TriEBwkZnILKkGZcofZoo4k62wVzXU18pbVkSB6gF4ahKuczXazhBhV/04ydwTI3zBiXcKXIk5kBQTVdUUkFq1FTEbAboX5Mma8oo86hOHOvLFg/sBJgPE4Kg8w3+5btkPt3acA+EygD6Esnps1MxWd+yzEFdQgeZzi4de5SMpZ6m4WEuFXulKVdYnMq12nUeCxOKrAMKFRyUoTgU2+VERzJSJgaH4iPBvj3Ejn2+wgooHra9y6oEgLQIHkfF1XYG76xJgpj8nN4GoMkcqmA+v07WXWkUGmaw+peezXh1kIkW9BG3VZ1Swe9Z8ODYK5Z6ExzcR+jMKlg+s50pywyqmHIB+8+eBddGApINUE/iFMVyvbW/Uo3/1uOy/8ynZPh96mhsKqswDZMrn9QWgY8j4rbZWssrXR2N+aNW73Y4cgLhYqfk6HFsouoiujqBIdM/A3/iAHAz9A7TZ+WRVqMQcg8iHfGufaTwAkRBXxfMLMgKRDP1NPzGmsTWcjSL9dXiyNKd08HsygtSP/YC3XrdqBESr23yDrfL2E9UZfg1cKPasZiHGJCC81ysjCV/fqbb0Sg7XwFzxqCcB53LbConqPGjDOdIZv1L+zlPOHY4Kneq6b/I+KgVl2HILaZ999vnjarerYhlKlvewYtaP1KyaEVgaNjTgJtWLxlx/V4Gn3ZUhHM1rxJdI2jg+gxhTnmJ6wzrAnxX7Af/722QINxstuuPMNgExH4eNBOzrb4SQaDxhVgQ1SiHDlSkzb5tVokiWHpq2dseIQ33LjvP4SfXxkCA==

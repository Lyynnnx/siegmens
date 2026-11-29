from sensor.SmokeSensor import SmokeSensor

class TestSmokeSensor:

    def setup_method(self):
        self.sensor = SmokeSensor("test-smoke")
        self.sensor._failure_rate = 0.0

    def test_normal(self):
        value = self.sensor.read()
        assert 0 <= value <= 10

    def test_fire(self):
        self.sensor.set_fire_mode(True)
        value = self.sensor.read()
        assert value >= 40
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=85c09511e4c23365a245b81eeb5c05560df76bb2d4e69b084405f529ecf6cd5b6d13f8dcfa0359787b75a752a26dacaffcdbbea1a53a33882e58dba18d1b94b1 sig=cwYLyiS6Sm3SH8hQDSIabNAAEFxYH8XJ5jbHF58HxLjKWWL6aqp5t/DmoLKXRNqF8j+wY4Fvd5ooFyj/fUoHxoWcnF54OOa/HmPWKxUr67Rt3yhFPwv8fSc2Ey0tUY2SbeDIp1xGM2y7Zd3ZfA5SMOuIUu8NvxKfhJ4skZbm60SFlMq36De/E47Bg5fybsejbc01iNW0ZsBDVpJSIiSuh6el677RFiOoYlPfI6GQs6iNqLjwyB7pF/jeD/5TKFy/2nIxXfT1xz8fTT71ikGgZnPkIYkxImEOUHt5GMj4pAf8Tm96qeuDYjTMiQfrLYw2wLwp8V+Ruet4ph0M7dsr/Bm1iaWndYcmNMkUE/XY1NVr+hvtGje79PdTGQJy6PvnyVJOxVJASgXmyIVdEowZyzt4EED5wVFAsyYYFKpTChT9O8D83yfKWVX3lQElMl6MotCZKrVxe+wZYWBlUj1H3/F79T+xPoRzquFAYbB0CXjrvgB46JbtV4X6zVNQKy6Of143ZabwIvIzbxh1Sj0NyyDpEgwHM+r7H4L5XyhYBPOwggbtnGEsVPNcZPH7zW0DXEbxHjGfHHj2BKIV+1Lq7zqWBVdS/BxHporIcrowLC+jzS/nmQ2C48xCJaW9yj+ZQfa6J9WT5KMCZeYvIa9MSAzhGqICmbqIDO3LVURCCR4z6k4mmjMVUt0pZk/R+h43aQq/QzAc6jtctL78eAeacgq7v/XsZC+6SLjqb/f+IwMQyk7k+VBG90PedgKZ4ReYdWQ91Nu3BKd53cuoT6ZVrjgeL0PlaKO0BJNqYLiya+fbhXMJQrpkX2h9PFoFbHUwi8YWQhZ9l9btMp1ba+kTDi3QkzEkZQNB23YofnUQyDusl+Z/VrfOJNxMBgcCLDFpQkqH3JR6Bepll9SgzpgpFfQh4WubKgPSGI8r8TV//Ld6BCDC5S0engsxFD4psm8lLJHZT2I7qcW/lnPvqc92+7yiDssfpU+jfn0dZN1BuGfvE8OV9F+ql9HtHQyKAFhli8L+MFWoTW/xkoy+CgYXkI8Potb2QTihIJMgbV8rt6WhhoaFShnUgjrIxFHtCh496O0EEd9hqO8UTYYXR2hK//ZP/s1Is8HlgyozkJvgFa2wMA9kjeqfFT/F+V7DuusCi1KNPHdo5Sd61KR6cDdpOFBMdBk1LoBUa1+3zT30i4n/0SBFYgbAUDF/ttzXsemxkR+nV4RH6bZm8Ty8eJpW65hHkFiZEVPp2JfgAbhfkVZTF1Gekz7EgxhXHacSVmrDbsLz2VdULZ4p0YR90DYQW3QwSO1I4vwQaSdC7dxk4hIdeKpFcrvxmf8sNj3vFCW7yg9/r2w8u7ryN0pnPu3j2w==

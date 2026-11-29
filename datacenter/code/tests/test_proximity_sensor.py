from sensor.ProximitySensor import ProximitySensor

class TestProximitySensor:

    def setup_method(self):
        self.sensor = ProximitySensor("test-prox")
        self.sensor._failure_rate = 0.0

    def test_ambient(self):
        value = self.sensor.read()
        assert value in [0, 1]

    def test_human(self):
        self.sensor.set_human_nearby(True)
        value = self.sensor.read()
        assert value == 1

    def test_fire(self):
        self.sensor.set_fire_mode(True)
        value = self.sensor.read()
        assert value == 1
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=6c21f5a962e196d3725c31ecd89b0515121fdcdb3e75142fe47a9b31a7066e0bf660d38044a31d53f01cb349df7ecb7077e79874f17bad83da4b2dbb4a690f4d sig=qzNFB9IHOjdK2DjGT/qpN6HMXhyeyN71x9VNkGjD8LiPf2Dz68gGXpd3bvpo9F9tMfi8eCr95x+Z9zv/7hCrifz0brB4jwqBAm0e3nB0zFejVTU+groJ1SAXhtiYIIkgWzKANuqLtUATmmoBdZ9p436BQTMNS/kIHp3L34J28ULF8gmJ4n4I6aD4wbPBQ1VFuz1TCOS+6BAdBzXO8aA4ULfcQYIbcM8eee6Mi9G4ckOUoY94I9FjP0dope5H67v5ujyx8AgdRshgZk+JK/Oef/Q8yCetgt6YJ6koViw71cQn7c8My3lDwbX1j7ELUlEFYM6AhRklqL4dktAvs4iqfkcUB9pe2C+1Cd9wcxTetbjGtgHu7hs7H9U93MQFCOFOhdlMLi91VC5l3y40j0+f8MU22i8EXOxz8c84gL6h9JNf1eub2WUBS/Updeo0aSXTaQv8t57mdUbcTIDrKUWKX+4BAk21AqW9juVr/NtzgeI2WvlE3k0aRi7aN4R4Jvr5GFTdKNdq9oBLsnCoc9Ficoed0eMzzmiKtrLwzwkHbRgyFPwaaRFWVjd3JdjYtJiZdxTLLUlf2w2qmp9We7fXE35978hrFFmAstlfUZ6wNDwo8i4+JpLeyrFl4Ub3FMGFfI5AXWcL1FRqQ5M6bhKNyatjNFWQFUN8TOu/Uat855y9t7twEWpUHT9DhKWpRkll0tX2Io9JS9bHaq6cazFYmtwv/Ne7/D4gZTlVP5hXGeV9nHOde/cIyLjfepDlKrkO/gcHFNXQmfXTSipOaXFjvNBaM/3fJQ/rKuQhRgFKwmjPhTstcEw77S0B4pkHfpuhI1PPiuTJf10KGu+jHRLwhVKx84+gOq3OKt3PLrep2WmHTQJXR2B921+5rZy9aZ8tKyvSWbDyhq7GIemcYclklol7mPTQ7eZO6ICFbQvoDXaD8ZesX/Wc+qiV1wAtsE0HhOaap2nZdAchKlFcd7keoST76j6792pKafsIrvsHxsUx+ka9tvmEL7u2XF+SsnvU1Yenvh04HiqCxZ8nEiizeS2BRwN5t0fKFkwzgV83Sj1ZQ5ghc2KTSaIFjNupdSonKHKU8FRrpH/14lv+PZOCmIZngZro7RLt3XXaUwMJPVcphfxZqu7mlQkbryzrTADb0JbpAttNdTSwzSX/v0Z42tLM1lVtQrjcj8HmzPGp6q0YFhgJ2pRFOmH4lm4xnr09Yl+gMculx1GKHTy74q4YqiV2M8g+JC63byKFL2uD6daJrUwMpMLO8G1/VmtoRmqt/jeR0rKYxC7XQVRtu3MP1xHDjTTfsRPP/Q0f2Lh4+iWwK35mBJPicOp5d4MYPuj+aWnEZ77eHBX+MDTl5T+o6g==

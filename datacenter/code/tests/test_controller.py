from controller.Controller import SensorController
from controller.DataCenterModel import DataCenter

class TestController:

    def setup_method(self):
        self.dc = DataCenter(team_id=1)
        self.controller = SensorController(self.dc)

    def test_register(self):
        self.controller.register_sensor("rack1-top-temperature",
                                        "temperature",
                                        "http://127.1.1.0:5000")
        assert "rack1-top-temperature" in self.controller.export_datacenter_status()

    def test_export(self):
        self.controller.register_sensor("rack1-top-temperature",
                                        "temperature",
                                        "http://127.1.1.0:5000")
        data = self.controller.export_datacenter_status()
        assert isinstance(data, dict)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=80a5414e4d4ab4c96ece19ce7660b1b60e8878be4d69f4a92899ce23d396ce569aff60ac6c2fb8ccedfe1e3dbb064e0916b05c2ee4049791887b917ad7de66d9 sig=ra9N+SMOHGyEx6nULGjrqaB3AkMIt44hpjBCUMIgIsqJZxc8DfdQXTS2gb9wYtsk85RyOHD/ROwIUm3Eay5AGfcHufWfspoGUvv/AIq87CgrVflLF5mYHCbxdPY+Tc6c+Pn9gkfnVxpuRO4yWs3D9V12psZUz4rQ8krZX/F6+/4r3XKncSe27vTTyzhp6GkvP3f8zJRgxBrOJMfDyDofdXrUG0lBUWm5f6zP5pCf4fvgG3gQRmVAUnL82kiL/h43W2o51BHNIPRh/Uoqf+WduIpMjLihKCpa9EyHq9mmEvxR3GkKAFsCcq+wRX9b2GnGh5vCp4JigHJ5G5Io11IJ2Qx9LhqYN8s4C3swn4IwL2MvrcrVkBww0RRcV0TiUsaxFgkYjT/cERgaIkfiM/dn7s/2UstTBbJxbGWnLQN3P5WbhnnAzkQnATddn4LGXQvH3j1/g8QOgrxQbr08JCrT1ynPr5ir+u3TkktapGPIDGxXXti0+3DVcJMypRxpYgIXXLKqpXCs1suEPRtaWgfaqg8ZkccoEotMX6vgIpxgnVL0WJl562Rqcvauq1Wk497ZBGQODZQA4thpX7S7vTCP+pr4ZZYkeEFtu/fer7LSggsCfAQGP08QYXn73f625VUdFYjCzR1Y8WQohbD0tMS4DjAHy3lKKjOjsCF/Cll08EZOyxl93O6BRlRyuTaUgzx/VO/BMhzMGSxpcnmAqROTmvGutiIElNrE/GMadwSNzjbF+vALhBVseBO5UyYAqUPPUstIJRVCY8S1XTUy7fB6BKrEZGDO6nGKgn5w62h8hfS8NS/91IxzIFQLsfIie1QzqvBVG326uPkgA8jG/1vXaQtEUMWel17jUQIbsDBCggbAB+pFfb16aTcAR338tXcvkdpxajctVu+Rkk+EUukImBTydeMiNb9sifJ+7N6Z7DYB0gfXpn2uWp52FX1Apea+URrPk37gIm9TTXQ3eyznXAoHb3J1L874DMoQIMNDBxUVFLA7Pf/d/Rni/oSw92MaqOx+8kWEkKtZiylA24Hpc9a5LBLFXxCoQTegHshCKRooXy0reQhrsPXYXz1ybFALDtkUwRZJjyabvVnOdfPGn5EeA+RZZh/KKVtBYIVJ5DdVpCnEJZwKpSsErGaVJvpdP7l696mKh6PyZ2AcrbAJkvgM6F7caKuTyAKmQYIkouz3OIb+iO0dQsDC+0r5pPtNcFqFcwyFqcPHZVABB6wbRzvEXNo5kDBmyhHm7IAi1Gje5H5dNuqLyCgiwSkINUlp/b4IRMCCXyiBY4N2m5Au6lcLulFOtCIoWr8Oa9X21HnH3XjnLL/R8ANs0put0H6PEEK5sCKtx4P0JOuN8DrZlw==

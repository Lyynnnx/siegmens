from flask import Flask
from api.SensorAuth import SensorAuth
from api.SensorFactory import create_sensor_api
from sensor.TemperatureSensor import TemperatureSensor

class TestSensorAPI:

    def setup_method(self):
        self.app = Flask(__name__)
        self.auth = SensorAuth(token="secret")
        self.sensor = TemperatureSensor("test-temp")
        self.sensor._failure_rate = 0.0

        bp, inject = create_sensor_api("temperature", self.auth)
        inject(self.sensor)
        self.app.register_blueprint(bp, url_prefix="/sensor/temperature")

        self.client = self.app.test_client()

    def test_status(self):
        r = self.client.get("/sensor/temperature/status",
                            headers={"Authorization": "Bearer secret"})
        assert r.status_code == 200
        assert "sensor" in r.json

    def test_read(self):
        r = self.client.get("/sensor/temperature/read",
                            headers={"Authorization": "Bearer secret"})
        assert r.status_code == 200
        assert "value" in r.json

    def test_control_value(self):
        set_resp = self.client.post(
            "/sensor/temperature/control/value",
            json={"value": 42.5},
            headers={"Authorization": "Bearer secret"}
        )
        assert set_resp.status_code == 200

        read_resp = self.client.get(
            "/sensor/temperature/read",
            headers={"Authorization": "Bearer secret"}
        )
        assert read_resp.status_code == 200
        assert read_resp.json["value"] == 42.5

        clear_resp = self.client.post(
            "/sensor/temperature/control/clear",
            headers={"Authorization": "Bearer secret"}
        )
        assert clear_resp.status_code == 200
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=2433ba3c08d6d8a06ac24c4e51c26847cb780a05e93aee5a79a37f9465cd4bdbaf586cb5a9b7f6c2e2a1c74025c529b273c4572369b0bbce00453cbcaae2b107 sig=r8il0IGYRCuhcQRvQXmnyn7c3dfU8+98JJjYKtNQ5J0Ws1IFkMfkN1TkURGC4wiTalzAR57A5RKJvG5ez2I7hKVTmsLk3fDmrgiUTtNr14wYz7rdP/jKzeOG6NJENkv3eh/rh/BKyj9hdjjsX9+52PP1uUimkOWkQvMd6d/K7ptLqUT21QN8Ck+2VX/7IkfShyAHIuDRn72Z5i63XDMWhb1k8Qp6Rq107U6c4QYEgJk3EoEWawH2vJtkxBOSK9A7ghnqGvx3T/o7zCKe7gj8v8AUFftqwczaASI4GSxL9xemW/2EI9LH1lp0iFILRgoHDLT/8p2W2u/5/rCmi81W/TqsdvAxj1UgOM6CVW8ueGOwkNG2Kwd9O/6neKZ1LR5yfmwASQbJRgsGyOUp4k2qjwugbYQBNaWbCei4u4Hr1ZOAYPD4eTbtt5G4qlh9VxDdnmp7HsY0SbbcLcnQblDTpFGX/JoFodVnB9q+5gtc67zggWdXo6dSnfb6uTmRn/Q6wKnq3gvLV5XlyLUyOJs6wINJY2W9IgmJ5yrpfnD2u7X3kuft9FEn4LG1nqxokSVWLUj/BKbCpmZUnjVcTaAJktdHlYjhxEAUfVwIVu3UHicVsPrgoclIkZ9s3fk94YEccrsIJhg1p/zrA0/YqsiaO22jlmZOqA3yQgxPos1ncWCfi4T6VvHw8pM5UReTHs++NHQReclh3onju+fQFm9NjQ/sX272p1m9qrdZDQSEH9skHV9qt9edMprBXnazGd5ysRGjmflrY6jzfyRWTJ9ufD+jwfyfZvrhmGrEEOJFHNXKoA1S+MJqHV9mqv7aQC7XSSdtLhzKAhRTiDrk1qu294hSTQKKJjvZGU8+jT7e6rCmYZrD1eYM4PgfWKiLRCMaT4QE0ByHncHkNO9UOkRvLDEfbf9AzUvnxq3nlUtBhxCo1upSDny2s7reOYuK00JjkXPEnBMprnyt1w19C4NCVLBWW7/2Q+Nb37YC2aspmnMI4gHwmvxHylsIaFaSCR+UUfZXXnNamkLRowWJxnRTPeVp5UyQXgv8THgdqoPGJ1sjT+M9VSRwYnqwMdNG0hulklzfMrfPzp2RQeeRXeOnhzGzZHXJyNEPCJSXRu2A3pez2XlQpl/3AVFv7Ommp4jjoqhHDR6DFl5bJHzB7RW4zyD8QlJsAERm20U5KYD287b18ivfIlrFCd5vcWIqUTjgn/FjtzINOZ4ZpGN0EQVNz2wuiM8uNkd7CfDQ79XK/0eDiXS5FGfrhQmICFOFYMHkCTY/gxj9yaShnkM2BMmRGQ6e4Umuxh5Iso4wFmzGI7GrCyJUEEpwd1wCN35jvHqOS8hf72E5E3GOS8dxg0BOTA==

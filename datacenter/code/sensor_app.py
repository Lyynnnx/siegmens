from flask import Flask
from api.SensorAuth import SensorAuth
from api.credentials import load_token
from api.SensorFactory import create_sensor_api

from controller import DeviceCatalog
from sensor.TemperatureSensor import TemperatureSensor
from sensor.SmokeSensor import SmokeSensor
from sensor.OxygenSensor import OxygenSensor
from sensor.ProximitySensor import ProximitySensor
from sensor.GenericSensor import GenericSensor

import os
import requests


SPECIALISED_SENSORS = {
    "temperature": TemperatureSensor,
    "smoke": SmokeSensor,
    "oxygen": OxygenSensor,
    "proximity": ProximitySensor,
}


def build_sensor(sensor_type: str, sensor_name: str):
    if sensor_type not in DeviceCatalog.SENSOR_TYPES:
        raise ValueError(f"Unknown sensor type: {sensor_type}")

    specialised = SPECIALISED_SENSORS.get(sensor_type)
    if specialised is not None:
        return specialised(sensor_name)

    return GenericSensor(sensor_name, sensor_type)


def create_app():
    app = Flask(__name__)

    SENSOR_TYPE = os.getenv("SENSOR_TYPE")
    SENSOR_POSITION = os.getenv("SENSOR_POSITION")  # top/bottom
    RACK_ID = int(os.getenv("RACK_ID"))
    TEAM_ID = int(os.getenv("TEAM_ID"))
    SENSOR_ID = int(os.getenv("SENSOR_ID"))

    CONTROLLER_HOST = os.getenv("CONTROLLER_HOST", "controller") 
    CONTROLLER_PORT = os.getenv("CONTROLLER_PORT", "6000")

    PUBLIC_SENSOR_HOST = os.getenv("PUBLIC_SENSOR_HOST", f"sensor_rack{RACK_ID}_{SENSOR_POSITION}_{SENSOR_TYPE}")
    PUBLIC_SENSOR_PORT = os.getenv("PUBLIC_SENSOR_PORT", "5000")
    AUTH_TOKEN = load_token("AUTH_TOKEN")

    auth = SensorAuth(token=AUTH_TOKEN)

    sensor_name = f"rack{RACK_ID}-{SENSOR_POSITION}-{SENSOR_TYPE}"
    sensor = build_sensor(SENSOR_TYPE, sensor_name)

    sensor_api, inject = create_sensor_api(SENSOR_TYPE, auth)
    inject(sensor)

    app.register_blueprint(sensor_api, url_prefix=f"/sensor/{SENSOR_TYPE}")

    try:
        controller_registration_url = f"http://{CONTROLLER_HOST}:{CONTROLLER_PORT}/register"
        sensor_public_url = f"http://{PUBLIC_SENSOR_HOST}:{PUBLIC_SENSOR_PORT}"

        requests.post(
            controller_registration_url,
            json={
                "sensor_name": sensor_name,
                "sensor_type": SENSOR_TYPE,
                "url": sensor_public_url
            },
            headers={"Authorization": f"Bearer {AUTH_TOKEN}"},
            timeout=5
        )
        print(f"[Sensor] Registered with controller at {controller_registration_url}")
    except Exception as e:
        print(f"[Sensor] Registration failed: {e}")

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=5000)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=ca2113325f55bd1247ac4a1218d48939aa05024f3b8b91e91d9f8d225ef879e60d1dea07fbdd5124e4bb1ace31c3d7c63270c4adf37bafd925c0fc2152f6f6ef sig=eS+HqhwAt5LB6FFyBAfwCEZM3aeN+dgf6x09RNsCHfFhBb1OX5eAG/QVnpbjcCuZZ0ldCJ8lumPjJxxW1Myphm/DdYF1gT689cCtJ53aB9NfnliHJRoU9H+lGuwNmE2TVrSstv2C4M+bbppQf6Wvevgta0wXubf3epyrasIR2DvArHmX2MEOBCYVgaVllVxrfj0xXF5EMj9hXsaIASFlWYh35d6EcNsKI/3RJSvQcqqvGOoZF89IHt+mWefIwUTI1OZoxupj+FCckpuFNbMFpqDyh4GRtT3HirivYyIglLVzU1s6U/EI5pSLQlovsfzprMsqaznyq43p4L/1M8ykXV/0OGufJ8lQa/IlAPYmXNemhWcXzv06zhhrQxUhKuOXlABbchCUhcFFkF8dFJSH1Pg29dW37p3iJmPrrtSGx2TyjXLL2L2bqUDsxempQPZKqQvz2f+kOTysxOfuPNp3hS1R+fZjYfmeFEr/FvLpU6b0Sl1K9+yGuZqlvhUEbhYTNKzN59te3ZDGGtaG/0fDQ117To+ONn6aGfR9foiGIv8Z1eJwDwjstR3Ta8O73kjUcW3t1QBW4JVjIceSFziynREsNyVsVFPUkEAt0jBUrFtoG9NH4xed45a7cp05kX10rZA/KokBBnCGy6Koh6rLVoLCEtQhZ84atwQ+xCPI7nUMO4b2BSVDX7y7AD8uWlGFbM3Z1Gsk160kdG96hHK8b8N4bT22Z9IJd3D8DDZIju7a/gHT4xDXV/qcCakdROjsSmuDa1AJ5L58by/BpgefKc8dsCDnje6XRWBqgePnvnQOfqlSv7bDpeQNIdhA1yZ0N2wq65XpQlwyUryHgy/Y/6sQEMZlVHW4JrJXhMnK7A4CD8oeScQhrhcPWzBuNlVIjJ4UPEABxL5PRszxs3DGoTZpcbUHOXpoHyu2sXR6WXb4tuq+AMU6yC7A0fE4wIwPwaLHwiEwMs1FvTfQq9vwWTOaLksgQhk8zIgZkOrg4W1LvUeQ1qNSp/Rpo6R5FjU9BgkN45ODDd1+F7P9BKLoQFfzcixwrKK/0IZ2NJgUIWx72yt+7e3soW+Empx8wa5n4EvpQnXQB2ml53cIOFNH98/uJjNxw7zRSm3HLTtmbZyHH52QkodWkI6rqff61Uwf7pqtQhzJgmbxKHxSD867j4KhOQKNkbD51pCaHFsW2SN5Q/eLeEFW5LMuwd9+hEZ2/qmmRDWoRph/2nBUY6JohM0DLuOhdSG6EtWbSKuK1VTQEnVfxJfM9SBjxvAw89DCHu7vJ0Nua9rWZH7fYkAmQvxdk6s00VDTfojnvC60KbtrA6PhiudRZTP8sPLLgWAlNaOMPbdCWDV3zYIY/cKrog==

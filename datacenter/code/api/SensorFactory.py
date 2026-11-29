from flask import Blueprint, jsonify, request

from api.SensorAuth import SensorAuth
from sensor.SensorError import SensorError


def create_sensor_api(sensor_name: str, auth: SensorAuth):
    """
    Creates a generic Flask Blueprint for a sensor type.
    The actual sensor instance must be injected later.
    """
    bp = Blueprint(sensor_name, __name__)
    sensor_instance = None

    def inject(instance):
        nonlocal sensor_instance
        sensor_instance = instance

    @bp.route("/read", methods=["GET"])
    @auth.require_auth
    def read_sensor():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        try:
            value = sensor_instance.read()
            return jsonify({"sensor": sensor_name, "value": value})
        except SensorError as e:
            return jsonify({"sensor": sensor_name, "error": str(e)}), 500

    @bp.route("/status", methods=["GET"])
    @auth.require_auth
    def status():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        return jsonify({
            "sensor": sensor_name,
            "failed": sensor_instance._failed,
            "recovery_status": sensor_instance._recovery_status,
            "threshold": sensor_instance._threshold,
            "external_override": sensor_instance._external_value is not None
        })

    @bp.route("/failure/permanent", methods=["POST"])
    @auth.require_auth
    def permanent_failure():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        sensor_instance.setPermanentFailure()
        return jsonify({"sensor": sensor_name, "status": "permanent failure set"})

    @bp.route("/simulate", methods=["POST"])
    @auth.require_auth
    def simulate():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        data = request.json or {}

        if "value" in data:
            try:
                sensor_instance.simulationWrite(data["value"])
                return jsonify({"sensor": sensor_name, "status": "value written"})
            except SensorError as e:
                return jsonify({"error": str(e)}), 500

        return jsonify({"error": "no simulation parameters provided"}), 400

    @bp.route("/control/value", methods=["POST"])
    @auth.require_auth
    def control_value():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        data = request.json or {}
        if "value" not in data:
            return jsonify({"error": "value field is required"}), 400

        try:
            sensor_instance.simulationWrite(data["value"])
            return jsonify({"sensor": sensor_name, "status": "controller value applied"})
        except SensorError as e:
            return jsonify({"sensor": sensor_name, "error": str(e)}), 500

    @bp.route("/control/clear", methods=["POST"])
    @auth.require_auth
    def control_clear():
        if sensor_instance is None:
            return jsonify({"error": "Sensor not initialized"}), 500

        sensor_instance.clearSimulationOverride()
        return jsonify({"sensor": sensor_name, "status": "controller value cleared"})

    return bp, inject
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=32bede88ca73aff07d3197f9f2d14832ac71d43bad2826e9f15d3f3af0dd0cbbc726f2a35bfa4f240a8bb846a9ab0d80ebc4713d208d2dd219551192412f6b3e sig=k667j7o+jj5DoZ8Orjz5D0WnCCyPGVXCdnwIuv1FMvijEKD+QIC7QxmLIl+Be2YdDMpP1iG/ZrKDNVZi2EwLFSck+EeLwGKqIFnb1VLLrGi3lclVCLeSMLHQ2bxTKYKjzDXY3wAaXmyJTd++yfbarcj8lBG82ZH1r6pJLwfFN0o5jwKpt3xIp3RRQ9BHvXl8cG7su+27NsYzARPJN8NTr8pZymMpcQ07M7CZvx1KS/Z+aRSZJHopKI/n8kyLAGdiyabk5dYqrAcsizmvSsY9PsaksHTz0MV4Fb6BHxgGMtT/SpNYDMi8jDFYiO6lfD7XXC0vgPE/ykZt9xE+hmuWKwkm/57wVxoC2SrsF0cSKvKfetn/I8fs/4ZkqcNrZqKsk24oZndXR462Yz1xQrqnV9ImiUUb+vvmmLtxoJYGiybda3SqFLNMPw9bs8X4MYt/vnV+ACWDZudJek3wKWoQhQKpzJT8aqBIzh/LX2rXqHtBUQEW3a7VRoYF9g8e1V6/JhtSsjZHn+q0F0x+1+ZRBi4U7zpIbPm4sD3Ketcc5B5FR5pFpMMppxssnCBxcTD3xx41rx235TPx9b/ouFTmHR5e2P2LHoDXu1vS0hZJ/TlOK/yPbbppFNDCh4KHfniKcHQCh8dUuid2NRakLJZGWMztpSoWWq9/D+DA5o13rYmNQG6I4hPVcWtgvsJNyWxZ2+eht2NoNcWzYLSdiJIgL4c/3GERgiMfgsjZwHU8xKtzyI9Pts/b6UG4TpFcHUWfhCq6QeTsb/UUjExxsBGx0xkEBPqicGsuH7XaqtlKe5v2cqn9iGOmXoas7U5qua49VUbBdp/Ycc3kqPj//YTMls8jvtq6HjamVcpdkaBkUJvqdi2i4JgTqx0aNEHXhECfNO90LNVENo1/KM6RMk3wIrC3rQvP4lDOuOQDB5lgxTBKbz1unjk/H1whgEHTk6QvEone4CQ3otCe9i3Y5Bh10NEIMsbuAYdfp5PQSv+tjGQaCCFvmeS0x1eMuGVCa/hNxg2Xy9RjcJ6UAhb6Vd3CTKAFKqXSPKKEzIqrUZjZN1ZqEKa1I/96vIyE4A/IdmuU7+JW7mdL27jo7kp5bcQ9GjWr5JYItyUhyQy+9J9S2lfBmWTxFzcc7a8N1m72HGhs/w0Go2P94wLqrj23OQNesnTksnmjBbLC6VnXkuGF1pgXnFN4UQyNZz/MZyuan7EJkqlMCOIY3mLtM1RK2FFJxd9UTYH/ADOwDzqRRunZNzptLC6ZU2qs2rrm1kyyxUgAslzjeq9Hg58q4mgr42FRJG3IvvO0upsbEV/UgkMy0rb6ukGXIzyXLa+VFqYdSJHZGRGYRUptgduoec1JjpMjUg==

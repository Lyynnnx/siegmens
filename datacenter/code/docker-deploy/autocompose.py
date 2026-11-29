import yaml
import os
import sys
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller import DeviceCatalog

# --- Read team-id from file ---
TEAM_FILE = "team_id.txt"

if not os.path.exists(TEAM_FILE):
    print("[ERROR] team_id.txt not found. Please create it with a valid team ID (1–254).")
    sys.exit(1)

with open(TEAM_FILE, "r") as f:
    try:
        TEAM_ID = int(f.read().strip())
    except ValueError:
        print("[ERROR] team_id.txt must contain a single integer.")
        sys.exit(1)

if TEAM_ID <= 0 or TEAM_ID >= 255:
    print("[ERROR] team-id must be between 1 and 254.")
    sys.exit(1)

print(f"[INFO] Using TEAM_ID = {TEAM_ID}")

# --- Data center layout ---
RACKS = 10
BASE_CONTEXT = ".."

# Every sensor type in the catalog exists in the controller simulation.
# Only the types listed here additionally get their own container, which keeps
# the default deployment small enough for a laptop.
_requested = os.getenv("SENSOR_CONTAINER_TYPES", "").strip()
sensor_types: list[str]
if _requested.lower() == "all":
    sensor_types = list(DeviceCatalog.SENSOR_TYPE_ORDER)
elif _requested:
    sensor_types = [t.strip() for t in _requested.split(",") if t.strip()]
else:
    sensor_types = list(DeviceCatalog.DEFAULT_CONTAINER_SENSOR_TYPES)

unknown = [t for t in sensor_types if t not in DeviceCatalog.SENSOR_TYPES]
if unknown:
    print(f"[ERROR] Unknown sensor types in SENSOR_CONTAINER_TYPES: {', '.join(unknown)}")
    sys.exit(1)

SENSORS_PER_RACK = len(sensor_types) * len(DeviceCatalog.SENSOR_POSITIONS)
print(f"[INFO] Containerised sensor types: {', '.join(sensor_types)} ({SENSORS_PER_RACK} containers per rack)")

VALID_REALISM_PROFILES = {"conservative", "realistic", "harsh"}
REALISM_PROFILE = os.getenv("SIMULATION_REALISM_PROFILE", "realistic").strip().lower()

if REALISM_PROFILE not in VALID_REALISM_PROFILES:
    print(f"[WARN] Invalid SIMULATION_REALISM_PROFILE '{REALISM_PROFILE}', falling back to 'realistic'.")
    REALISM_PROFILE = "realistic"

print(f"[INFO] Using SIMULATION_REALISM_PROFILE = {REALISM_PROFILE}")

def sensor_name(rack, pos, stype):
    return f"rack{rack}-{pos}-{stype}"

def sensor_id(pos, stype):
    base = DeviceCatalog.SENSOR_POSITIONS.index(pos) * len(DeviceCatalog.SENSOR_TYPE_ORDER)
    return base + DeviceCatalog.sensor_type_index(stype)

compose: dict[str, Any] = {
    "version": "3.8",
    "services": {},
    "networks": {
        "dcnet": {
            "driver": "bridge",
            "ipam": {
                "config": [{"subnet": f"10.{TEAM_ID}.0.0/16"}]
            }
        }
    }
}

# --- Credentials ---
# The token is never written into docker-compose.yml. Compose substitutes it from
# the shell or from docker-deploy/.env (created by ensure_env.py) when it starts
# the containers, and stops with this message if it is missing.
TOKEN_REF = "${AUTH_TOKEN:?AUTH_TOKEN is not set - run python ensure_env.py}"

# --- Controller ---
compose["services"]["controller"] = {
    "build": {
        "context": BASE_CONTEXT,
        "dockerfile": "docker-deploy/Dockerfile.controller"
    },
    "container_name": "controller",
    "environment": {
        "SIMULATION_REALISM_PROFILE": REALISM_PROFILE,
        "SIMULATION_TICK_HZ": os.getenv("SIMULATION_TICK_HZ", "1.0"),
        "SIMULATION_TIME_SCALE": os.getenv("SIMULATION_TIME_SCALE", "5.0"),
        "SIMULATION_GUARDRAILS_ENABLED": os.getenv("SIMULATION_GUARDRAILS_ENABLED", "0"),
        "CONTROLLER_AUTH_TOKEN": TOKEN_REF,
    },
    "networks": {
        "dcnet": {"ipv4_address": f"10.{TEAM_ID}.254.1"}
    },
    "ports": ["6000:6000"]
}

# --- Dashboard ---
compose["services"]["dashboard"] = {
    "build": {
        "context": BASE_CONTEXT,
        "dockerfile": "docker-deploy/Dockerfile.dashboard"
    },
    "container_name": "dashboard",
    "depends_on": ["controller"],
    "environment": {
        "CONTROLLER_AUTH_TOKEN": TOKEN_REF,
    },
    "networks": {
        "dcnet": {"ipv4_address": f"10.{TEAM_ID}.254.2"}
    },
    "ports": ["8000:8000"]
}

# --- Sensors ---
for rack in range(1, RACKS + 1):
    for pos in DeviceCatalog.SENSOR_POSITIONS:
        for stype in sensor_types:
            sid = sensor_id(pos, stype)
            ip = f"10.{TEAM_ID}.{rack}.{sid}"
            name = sensor_name(rack, pos, stype)

            compose["services"][name] = {
                "build": {
                    "context": BASE_CONTEXT,
                    "dockerfile": "docker-deploy/Dockerfile.sensor"
                },
                "container_name": name,
                "environment": {
                    "SENSOR_TYPE": stype,
                    "SENSOR_POSITION": pos,
                    "RACK_ID": str(rack),
                    "TEAM_ID": str(TEAM_ID),
                    "SENSOR_ID": str(sid),
                    "CONTROLLER_HOST": "controller",
                    "CONTROLLER_PORT": "6000",
                    "PUBLIC_SENSOR_HOST": name,
                    "PUBLIC_SENSOR_PORT": "5000",
                    "AUTH_TOKEN": TOKEN_REF
                },
                "networks": {
                    "dcnet": {"ipv4_address": ip}
                },
                "depends_on": ["controller"]
            }

# --- Write docker-compose.yml ---
with open("docker-compose.yml", "w") as f:
    yaml.dump(compose, f, sort_keys=False)

print("[INFO] docker-compose.yml generated successfully.")
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=26b29d4fd29cf52267b3628c301d762fbfdcc741010fc70d5d7eaddfe26d25582242433fc5e2282d39ca588ae53d5f9d5c4b6faf944817259d743fe290d3b8ab sig=Yy+/Q0Eo/f9TMkioAixYnJjLminjo4okLydEzRm8C/fVbeRZn2/NhXpfIcrcht0z7eZld5koVCTHImuJ345JbKnx6BZrlKNoknidnkdYv6aOjbErBh7QTZeT1Gpde0n0XNo5/3KZqJsaTBgoiWbBgyxYcRHaSwUmPCQftVVGY4cHpTMHLBbys8Npk81duqbIyrNzefS4pCrAYZd3frIHbaM7A0OoJMgUkZQ9xPOqoCMjrmmsEI6+X6KPYiJr/CEBdZBRSdyl/dxxvX2Mr3WFjhiW74sdPbJIryNGbpVjfGLVve4LFBnKTkm87CXkA3KLjW6c7EdbJ9KA3YME5oPWZr1tNMZWVfSNTvOLoLHy3awt9gPswf9oR3s2XNLoQys7UKR8Jzl/xJ7bOUj1D+9dZ8kQvqXFcqx5vz6QNCzAHtWljKRoMUSSFyt+3Z55QUvGiG/Qaj3RI9eOHimaYo1sQPKA5tm8HuEqp9dC9bLzNZjTry5SpQ3ZKF2SkLeoScnxm28yccAIZRVML2MzcabDO32GMfb+OrLLmLykJKtIzk9dS34ibMprrh4zEY+tdlJTxXoD4LmXdXUNFv5FWlTIhpjKIuUUGkUN6TRDIganRToA2ZZX3yvpFLgOanbqsGMRqtzKVHuKPgowflEpExgx5sAMtaqo/ydp+Mt/aI4KrGNAEPD/yZ7bBdNSp3Kb6Mn76R8a34yapqgI9FmqbGfyi8zgh7sD2C4rsW0HMB+uSQ8Li2L3K0kOq2aQvUxx3hWeK/6F/YKzQzQlVSVEFoASb2RZrWKKHsst70xTti/oqagEnqVibdifiegn8OAF5PrrQUeKwvfV65BkhnUaX5lMPb1uQYH/Mb9VibKtb5uEw4ayuE6TUaF73xBP0ODVtv0KyeLzkO/nP+MaQHeGTTtyfD+KxZnol3PBMSlz9I4viFZ7ZE2Z//mWrHCbRHfiVs0pBknVzhQQz5UWThin0NlhA1zqpS34p01hBqKria0u8oieRNnw8xGh33nFze87fgqzp9nLAYpAJU0MucpKV7snbKj9SDrSHUMm+1YG8LODYRhwxCnzkVLoDRGczcjbTDj0W3fSQQJ7wOhrbIbzH7qh+bztVCKPbiRxwr58wjYDNrqT+paYkNeVpnomY/H5eoOaS4JRqd0w/t9PAk9kWdrz7s6mctlZbALPV0SpjiRNzCPD/njHjKUmWQBycmDmAsTKmiSHdc9vpHbZAJvteeioMSWaECS5Y373vR6UDMA0gsdOkVPICgV4WR6wLXsl4QXSjaOmYzXqSjJufieCbUhds2nl9kZLHIdkViD8q3FjTpx0+q3KooF6nwGyC19XdUT1OTDoU+oIMcKYGTCRgP5F/A==

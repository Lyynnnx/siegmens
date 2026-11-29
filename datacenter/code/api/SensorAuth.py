from flask import request, jsonify
from functools import wraps

from api.credentials import tokens_match

class SensorAuth:
    """
    Generic authentication handler for sensor APIs.
    Supports BasicAuth and Bearer Token authentication.
    """

    def __init__(self, username=None, password=None, token=None):
        if not token and not (username and password):
            raise ValueError("SensorAuth needs a token, or a username and a password; there is no open mode.")
        self.username = username
        self.password = password
        self.token = token

    def require_auth(self, func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Bearer Token
            auth_header = request.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                provided_token = auth_header.split(" ", 1)[1]
                if tokens_match(provided_token, self.token or ""):
                    return func(*args, **kwargs)
                return jsonify({"error": "Invalid token"}), 401

            # BasicAuth
            auth = request.authorization
            if auth:
                if (tokens_match(auth.username or "", self.username or "")
                        and tokens_match(auth.password or "", self.password or "")):
                    return func(*args, **kwargs)
                return jsonify({"error": "Invalid credentials"}), 401

            return jsonify({"error": "Authentication required"}), 401

        return wrapper
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=8691f082363baf1fb130938f47723d601da91705a0bf6abc9f013f13a08359db2203d73334fbf84992ff0a8762367170b84cd85c9441f107d9ad6cdb788e2217 sig=R95sPUbt+dKyBAwCrR9Zs4JVbOjoMpsrQi4cr4xNgSN2VlJUJx6o4Ldy54buffzS9gg6zgB/1fWeCfk9mffa4JGxX/B6sAPeuVaYtcjVoH0QShUYVYqnu5n3Z6WwOUQq21hKAznFIKqn2s6DtOUXXR3E4IKiofpeyRxxc+YwXO6RH4mfCCGJ88njWJ3HeZx1PhMBUNUDYgGqK97zYRx5LgPhOAb4tQUv0VNv/FiE5Ag6Uftwn/PwQa64t3tplC58bW9G+M/KeOzXU54eGeylfCpXEZAfFHI4Qc0aoemLuaMHBoBbp+KZVZhmk92kgi9X9Y/5Ko8X2VocEmQGyIoALooD5hz6OeKEhA4TciHyn4vpgzlzsX4lV9/3AzpHMwNzm14PkFjNOhNPBY9xdo+r5muY3Lpa5BajU1WIhmdt3NpfeOEpr1FzktMEQOEsWtQJJifHUTBuliJDICc0PFOPznzsUhhJWVzFmtbLZt6RmwCGxw3pZ2y+1JdXbu2Ft8wskk7lQn/Xy6DsWE7nDCO7Vy0iuhiDSfnWV9IaU0/bNy0DoPy1KA/CMuD3KnvqvS/IBd6vw9z6vKrJ7m7w7d1egfcvHuOktfbkiYPn8/q3l/fjoePnamWYCu1JNGXsbjhcJTuK5rIApB6QwPaq0o0QUEYLDow8iETVQKqEIETrJiCSNdU2TZ+pJwxKm/y2lzIUuFXwx/AdhSane/wSvftKUsq3MiZLzH3IdwMYCyJcVAsnyUxcsgIY5GWgQMqwhXLnP4yPJ7zBdZdNWwMrt6rGW7lbOu7/Yufymi1H/v9tjwLzDs/N1H/vYkXoLOJEgFZtfwOZzwGBtGoOT3V6tIw/blAUK+8lPIxf6HSGQg5fKIAoKVoxmY8U6U0f5Dx+forEa+2/QhGRszy5TBMI+OnuKTaZxdTff7cOmO/u5OPSti1oickcVam9bEs8iql/2SblLI3zKriQO9oorq6YIka3sYsLQuEXbictSwEXHakrjIkxvHGyktthc4fjR2pK8InRu2m0lInviBURJNJphKOkoQGJ1swVFedL1d56UcFKoAElC8Ysfbenv/OChFMe9nYkjUhcmltTpt9BJQP+y2fvB02slb72ZYIvLcxji4q6jufQOtXvvpwQZOZ4lUuZ9kipsykbrg8W1k7mkEkvn0W6fCD974an0ewrGRk6OgyzuV9gDRC8AdVC1SBkKwXjFMec+VSY3VgK4Fm53HlpMm9Ezwj5w7hxK5n4BJm3+rwFFCPbIfdNv0iaMKAhpU0rGyHPoHg4Z06/R1L7yoqgUbmH8YWZ185YOGEGVYApKkBNmAJNGvCuP4mSry7B5ZkPc0Q+iw95mZ7X71mByswu02m6dA==

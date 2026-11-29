# /code/gunicorn.conf.py
"""
Production server config for the controller.

Exactly one worker, always. The simulated world lives in process memory and is
advanced by a background clock thread, so a second worker would serve a second,
divergent world. Concurrency comes from threads, which are safe because the
controller guards its state with a reentrant lock.
"""

import os

bind = f"0.0.0.0:{os.getenv('CONTROLLER_PORT', '6000')}"

workers = 1
threads = int(os.getenv("CONTROLLER_THREADS", "8"))
worker_class = "gthread"

# Keep the clock in the worker process, not the master.
preload_app = False

timeout = int(os.getenv("CONTROLLER_TIMEOUT", "60"))
graceful_timeout = 20
keepalive = 5

accesslog = os.getenv("CONTROLLER_ACCESS_LOG") or None
errorlog = "-"
_log_level = os.getenv("CONTROLLER_LOG_LEVEL", "WARN").strip().lower()
# gunicorn knows "warning" but not "warn"; unknown values fall back like the app does.
_log_level = "warning" if _log_level == "warn" else _log_level
loglevel = _log_level if _log_level in {"debug", "info", "warning", "error", "critical"} else "warning"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=e224240e8f686be7b23ecb25612943131c9e22df0a15438f629c1d58e2ca059846f2eb3c41f41e69d6afc0a4643662d0a676142746189d26812abaa254eec415 sig=vPk1hLblOR33Aw9TSzn/IjyEYiXPDPkzLWKJKuJgXvfvOqp3/u4WdVRIUUr1ln0APpqRAeCsWEyfMSijoQSeP6v+rMJzOyb7lxGQl3i2EnAvqAyeoZ/8SeOxxPtOigiWWzYeb8icA/47+WZhX2cJGuWOCSrFgNAH8nIQsilabKR3qWREmzn4FwPB/ReMhXxjv+N9JSMlhHjPBlmGrnmzy7UkYJbWipyg2cAugT0MNnsBKGFVHWSIo6WC683Y9RYC+uE1jtjTj+A++GKpPlqYo9yt23NMHJEUBsoTyGraKpJW1c1iu7abvx6IwYraSD39AtMbGUom04M9XnDNjbNwTXdzLa5UQXoocX2wYqMIfxnPayT4G/gC0auLeL0oWeCrhmnhAp+mxeKjdVra7/lOpa8AQL7DixgtUdjqhWq1iXm+louPTEQDpURjbo6nDV57Ja6vwnn/GhfxDZhmUd1Ra1TZQxJz8MIszTeS3tzxfFRBptmgLyVtkEJTTPSDy2Qbw9c+DwM7W2JUcKtK6tQ6uB3ARUmjOMpYpIN7HSkA+Vtw0NaMlkaEADZPSfARKG6akPW+IhWuVYOpo0uBynulBXudIEoruqMWuS2s83phSp51VkmwpLIxD/PXMm7rZVx6Bmowdn6fr8f72QPTD7tjFPfBA04NCU398PUITlPoXoUnK1Qej2BaJYVpyZCVEHox9YzMK0W+oitNY3aOiVwN5Eww8f8ECfhXgQxgsgbC51oXU+OV1RqDX2KPfUn7bPnFpKg+ZUKC1vJ59nm0F3xEwdvRf7NeW2+ETxAmnHKSj0mJxaaN5JAQ95mCde5+wyJscC29NXyuIz3y9GLwBMideYrjoxl9tI7WJVHOvc2obOb5UD6c2zisM5pnJUsPJXoG5DPp3mrv1zTIMYrFt+vU9oAwfXiKEGe4vWsY+F6Hr2lI0HonZYIMfiX0iW96Ue+MaeKh2U+1fT9iGP6NtYXldZWu+TQUqkygDiDH/4hnVVlRFNKDudUfvmE+OvNwNSxncGDAYARE6S4lJf3G6LUXR48kZoEeoRNmLa5wmyc927LKK6cHfF0whRfUu9sk2T8/Z3MRekgDbhvB+cc0BeFX4OY8TJ6F70TkcYVsBQjwTkGxa3hw/RA2KLKg19RAVU8+H6wGmTzTPJsBSdxgKeKGVOE24fi5mwOjurVICYgTVCA1jOEzzSlE+0D+OZzPjIW53T+YQj90JzWsj93JLC+6EJMBn1AhzQVWmyDZvUdf1HboMY1dWVbbIMHQU/HSntocqGMqhm6aHwAlW8DBYpmLjv06b6k4o1iIlOFStj+zhF/SxuqinmzfzELQ1AiwtD4oYopV42h9FUzrD6/1LNGWGw==

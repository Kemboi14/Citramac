from .dev import *  # noqa: F401,F403

# locmem stores sent messages in django.core.mail.outbox instead of talking
# to a real SMTP server (Mailhog in dev/docker-compose) — standard Django
# test practice, lets auth-flow tests read the OTP that was "emailed".
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# The whole suite shares one locmem cache and one address: the default API
# throttles (G19) would start refusing unrelated tests. Tests of a throttle
# patch its rate down.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_RATES": {
        **REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],  # noqa: F405
        "anon": "100000/min",
        "user": "100000/min",
    },
}

"""Gunicorn reads this from its working directory (/app) on every start.

The master records SYSTEM_START once it is ready to serve and SYSTEM_STOP as it
exits, so the audit trail shows when the API was up (DHA gap G31).
"""


def _audit(server, action):
    import os

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")
    import django

    django.setup()
    from django.db import connections

    from apps.sysadmin_audit.audit import write_system_event

    try:
        write_system_event(action)
    except Exception:  # an unwritable trail must not stop the API starting or stopping
        server.log.exception("Could not write %s to the audit trail", action)
    finally:
        connections.close_all()  # workers fork from the master: never share its connection


def when_ready(server):
    _audit(server, "SYSTEM_START")


def on_exit(server):
    _audit(server, "SYSTEM_STOP")

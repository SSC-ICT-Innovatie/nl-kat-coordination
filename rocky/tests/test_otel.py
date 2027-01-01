import os
import subprocess
import sys

DJANGO_OTEL_MIDDLEWARE = "opentelemetry.instrumentation.django.middleware.otel_middleware._DjangoMiddleware"


def test_tracing_adds_django_request_middleware():
    """With tracing enabled, the OpenTelemetry Django middleware must end up in
    MIDDLEWARE, or Rocky creates no server spans for web requests (#5611).

    Settings are evaluated once per process, so this runs in a fresh one."""
    env = {
        **os.environ,
        "SPAN_EXPORT_GRPC_ENDPOINT": "http://localhost:4317",
        "DJANGO_SETTINGS_MODULE": "rocky.settings",
    }
    code = "import django; django.setup(); from django.conf import settings; print('\\n'.join(settings.MIDDLEWARE))"

    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)

    assert result.returncode == 0, result.stderr
    assert DJANGO_OTEL_MIDDLEWARE in result.stdout.splitlines()

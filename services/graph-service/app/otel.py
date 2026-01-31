from __future__ import annotations

import os
import sys

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def _otel_sdk_disabled() -> bool:
    value = os.getenv("OTEL_SDK_DISABLED", "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True

    # Avoid exporting spans during unit tests.
    return "pytest" in sys.modules


def setup_tracing() -> None:
    if _otel_sdk_disabled():
        return

    service_name = os.getenv("OTEL_SERVICE_NAME", "ibagk-graph")

    resource = Resource.create(
        {
            "service.name": service_name,
        }
    )

    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)

    exporter = OTLPSpanExporter()
    provider.add_span_processor(BatchSpanProcessor(exporter))


def get_tracer():
    return trace.get_tracer("ibagk.graph")

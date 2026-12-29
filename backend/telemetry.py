"""Emit portable, content-free spans. Job rows carry W3C traceparent."""

import os
from contextlib import contextmanager
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from controls import trace as current_id

provider = TracerProvider()
if os.getenv("TRACE_STDOUT") == "1":
    provider.add_span_processor(
        SimpleSpanProcessor(
            ConsoleSpanExporter(formatter=lambda span: span.to_json(indent=None) + "\n")
        )
    )
tracer = provider.get_tracer("folio")
wire = TraceContextTextMapPropagator()


def carrier():
    out = {}
    wire.inject(out)
    return out.get("traceparent", "")


@contextmanager
def span(name, parent=None):
    ctx = wire.extract({"traceparent": parent}) if parent else None
    with tracer.start_as_current_span(
        name, context=ctx, record_exception=False, set_status_on_exception=False
    ) as item:
        token = current_id.set(format(item.get_span_context().trace_id, "032x"))
        try:
            yield item
        except BaseException:
            item.set_status(trace.StatusCode.ERROR)
            raise
        finally:
            current_id.reset(token)

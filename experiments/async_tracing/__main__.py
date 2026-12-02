"""Measure the same pre-resolved shop call with no-op and SDK telemetry."""

import asyncio
import json
import platform
import statistics
import sys
import time
from collections.abc import Sequence
from typing import cast

from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.sampling import DEFAULT_ON
from opentelemetry.trace import NoOpTracerProvider

from examples.shop.orders.place_order import PlaceOrder
from examples.shop.reporting.service import ReportingService
from experiments.async_tracing import Boundaries, traced_shop


class DiscardExporter(SpanExporter):
    def __init__(self) -> None:
        self.count = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.count += len(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


async def sample(enabled: bool, warmups: int, count: int) -> float:
    exporter = DiscardExporter()
    tracer_provider = (
        TracerProvider(sampler=DEFAULT_ON) if enabled else NoOpTracerProvider()
    )
    reader = InMemoryMetricReader()
    meter_provider = (
        MeterProvider(metric_readers=[reader]) if enabled else NoOpMeterProvider()
    )
    if enabled:
        assert isinstance(tracer_provider, TracerProvider)
        tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    boundaries = Boundaries(
        tracer_provider.get_tracer(__name__), meter_provider.get_meter(__name__)
    )
    events: list[str] = []
    app = traced_shop(boundaries, {"widget": warmups + count}, events)
    async with app.lifespan():
        async with app.operation() as operation:
            orders = await operation.get(PlaceOrder)
            rows = cast(ReportingService, orders.reporting).repository.rows
            for _ in range(warmups):
                await orders.place("widget", 1)
                rows.clear()
            start = time.perf_counter_ns()
            for _ in range(count):
                receipt = await orders.place("widget", 1)
                rows.clear()
            elapsed = time.perf_counter_ns() - start
            assert receipt.quantity == 1 and orders.session.placed == warmups + count
    assert events == ["stock.open", "session.open", "session.close", "stock.close"]
    assert exporter.count == (2 * (warmups + count) if enabled else 0)
    if enabled:
        assert isinstance(tracer_provider, TracerProvider)
        assert isinstance(meter_provider, MeterProvider)
        tracer_provider.shutdown()
        meter_provider.shutdown()
    return elapsed / count


async def run(warmups: int = 500, count: int = 5000, rounds: int = 7) -> dict:
    values: dict[str, list[float]] = {"disabled": [], "enabled": []}
    for index in range(rounds):
        for enabled in (False, True) if index % 2 == 0 else (True, False):
            values["enabled" if enabled else "disabled"].append(
                await sample(enabled, warmups, count)
            )
    disabled = statistics.median(values["disabled"])
    enabled = statistics.median(values["enabled"])
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "event_loop": type(asyncio.get_running_loop()).__name__,
        "warmups_per_round": warmups,
        "calls_per_round": count,
        "rounds": rounds,
        "round_ns_per_call": values,
        "median_ns_per_call": {"disabled": disabled, "enabled": enabled},
        "enabled_minus_disabled_ns": enabled - disabled,
        "enabled_over_disabled": enabled / disabled,
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))

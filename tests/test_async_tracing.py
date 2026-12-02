import asyncio
from typing import cast

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import DEFAULT_ON
from opentelemetry.trace import StatusCode, get_current_span

from examples.shop.contracts import Inventory, OutOfStock, Receipt
from examples.shop.inventory.storage import Stock
from examples.shop.orders.place_order import PlaceOrder
from experiments.async_tracing import Boundaries, TracedInventory, traced_shop


@pytest.fixture
def telemetry(monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_off")
    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider(sampler=DEFAULT_ON)
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    boundaries = Boundaries(
        tracer_provider.get_tracer(__name__), meter_provider.get_meter(__name__)
    )
    yield boundaries, exporter, reader
    tracer_provider.shutdown()
    meter_provider.shutdown()


def points(reader):
    data = reader.get_metrics_data()
    if data is None:
        return []
    return [
        point
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        for point in metric.data.data_points
    ]


def test_business_boundaries_not_provider_resolution_and_bounded_metrics(telemetry):
    boundaries, exporter, reader = telemetry

    async def run():
        app = traced_shop(boundaries, {"widget": 3}, [])
        async with app.lifespan():
            async with app.operation() as operation:
                orders = await operation.get(PlaceOrder)
                inventory = await operation.get(Inventory)
                assert not exporter.get_finished_spans() and not points(reader)
                assert await orders.place("widget", 1) == Receipt("widget", 1)
                assert await inventory.available("widget") == 2
                # The public same-module entry is suppressed, not a second boundary.
                with boundaries.enter("inventory", "available"):
                    assert await inventory.available("widget") == 2
                with pytest.raises(ValueError, match="unknown module boundary"):
                    boundaries.enter("orders", "reserve").__enter__()

    asyncio.run(run())
    spans = exporter.get_finished_spans()
    assert [s.name for s in spans] == [
        "inventory.reserve",
        "orders.place",
        "inventory.available",
        "inventory.available",
    ]
    child, parent = spans[:2]
    assert child.parent.span_id == parent.context.span_id
    assert child.context.trace_id == parent.context.trace_id
    assert parent.parent is None
    assert all(s.status.status_code == StatusCode.UNSET for s in spans)
    observed = {
        (p.attributes["module.name"], p.attributes["outcome"]): p.value
        for p in points(reader)
    }
    assert observed == {("orders", "ok"): 1, ("inventory", "ok"): 3}
    assert all(set(p.attributes) == {"module.name", "outcome"} for p in points(reader))


def test_errors_cancellation_and_context_restoration(telemetry):
    boundaries, exporter, reader = telemetry

    async def run():
        app = traced_shop(boundaries, {"widget": 0}, [])
        async with app.lifespan():
            async with app.operation() as operation:
                orders = await operation.get(PlaceOrder)
                inventory = await operation.get(Inventory)
                with pytest.raises(OutOfStock):
                    await orders.place("private-sku", 1)
                assert not get_current_span().get_span_context().is_valid
                await inventory.available("widget")
                entered = asyncio.Event()

                async def cancelled():
                    try:
                        with boundaries.enter("orders", "place"):
                            entered.set()
                            await asyncio.Event().wait()
                    finally:
                        assert not get_current_span().get_span_context().is_valid
                        with boundaries.enter("inventory", "available"):
                            pass

                task = asyncio.create_task(cancelled())
                await entered.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                # The parent task and a later same-module operation are unaffected.
                assert not get_current_span().get_span_context().is_valid
                with boundaries.enter("orders", "place"):
                    pass

    asyncio.run(run())
    spans = exporter.get_finished_spans()
    assert [s.name for s in spans] == [
        "inventory.reserve",
        "orders.place",
        "inventory.available",
        "orders.place",
        "inventory.available",
        "orders.place",
    ]
    assert [s.status.status_code for s in spans] == [
        StatusCode.ERROR,
        StatusCode.ERROR,
        StatusCode.UNSET,
        StatusCode.ERROR,
        StatusCode.UNSET,
        StatusCode.UNSET,
    ]
    assert spans[0].parent.span_id == spans[1].context.span_id
    assert all(span.parent is None for span in spans[2:])
    assert spans[3].status.description == "cancelled"
    assert all(
        s.events and s.events[0].name == "exception"
        for s in (spans[0], spans[1], spans[3])
    )
    observed = {
        (p.attributes["module.name"], p.attributes["outcome"]): p.value
        for p in points(reader)
    }
    assert observed == {
        ("inventory", "error"): 1,
        ("orders", "error"): 1,
        ("inventory", "ok"): 2,
        ("orders", "cancelled"): 1,
        ("orders", "ok"): 1,
    }
    assert "private-sku" not in str(observed)


def test_concurrent_tasks_keep_separate_module_and_trace_context(telemetry):
    boundaries, exporter, _ = telemetry

    async def run():
        entered = [asyncio.Event(), asyncio.Event()]

        async def worker(index):
            module, outer_op, inner_module, inner_op = (
                ("orders", "place", "inventory", "reserve")
                if index == 0
                else ("inventory", "available", "orders", "place")
            )
            with boundaries.enter(module, outer_op):
                outer = get_current_span().get_span_context()
                entered[index].set()
                await entered[1 - index].wait()
                with boundaries.enter(inner_module, inner_op):
                    inner = get_current_span().get_span_context()
                    await asyncio.sleep(0)
                    assert get_current_span().get_span_context() == inner
                assert get_current_span().get_span_context() == outer
            assert not get_current_span().get_span_context().is_valid

        await asyncio.gather(worker(0), worker(1))
        assert not get_current_span().get_span_context().is_valid

    asyncio.run(run())
    spans = exporter.get_finished_spans()
    roots = [s for s in spans if s.parent is None]
    children = [s for s in spans if s.parent is not None]
    assert len(roots) == len(children) == 2
    assert roots[0].context.trace_id != roots[1].context.trace_id
    for root in roots:
        child = next(s for s in children if s.parent.span_id == root.context.span_id)
        assert child.context.trace_id == root.context.trace_id
        assert child.attributes["module.name"] != root.attributes["module.name"]


def test_benchmark_smoke(monkeypatch):
    from experiments.async_tracing.__main__ import run

    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_off")
    result = asyncio.run(run(warmups=2, count=3, rounds=2))
    assert all(len(samples) == 2 for samples in result["round_ns_per_call"].values())
    assert all(value > 0 for value in result["median_ns_per_call"].values())


def test_concurrent_resolved_orders_have_separate_traces(telemetry):
    boundaries, exporter, _ = telemetry

    async def run():
        app = traced_shop(boundaries, {"widget": 2}, [])
        ready = [asyncio.Event(), asyncio.Event()]
        async with app.lifespan():
            async with app.operation() as left, app.operation() as right:
                orders = [await left.get(PlaceOrder), await right.get(PlaceOrder)]
                stock = cast(Stock, cast(TracedInventory, orders[0].inventory).stock)
                original = stock.reserve
                calls = 0

                async def interleaved(sku, quantity):
                    nonlocal calls
                    index = calls
                    calls += 1
                    ready[index].set()
                    await ready[1 - index].wait()
                    await original(sku, quantity)

                stock.reserve = interleaved
                receipts = await asyncio.gather(
                    *(order.place("widget", 1) for order in orders)
                )
                assert receipts == [Receipt("widget", 1), Receipt("widget", 1)]
                assert not get_current_span().get_span_context().is_valid

    asyncio.run(run())
    spans = exporter.get_finished_spans()
    roots = [span for span in spans if span.name == "orders.place"]
    children = [span for span in spans if span.name == "inventory.reserve"]
    assert len(roots) == len(children) == 2
    assert roots[0].context.trace_id != roots[1].context.trace_id
    for root in roots:
        child = next(
            span for span in children if span.parent.span_id == root.context.span_id
        )
        assert child.context.trace_id == root.context.trace_id


@pytest.mark.parametrize("bad_message", [False, True])
def test_cancellation_of_orders_propagates_through_inventory(telemetry, bad_message):
    boundaries, exporter, reader = telemetry

    class Unformattable(str):
        def __str__(self):
            raise RuntimeError("cannot format cancellation message")

    message = Unformattable("cancel") if bad_message else "cancel"

    async def run():
        app = traced_shop(boundaries, {"widget": 1}, [])
        entered = asyncio.Event()
        async with app.lifespan():
            async with app.operation() as operation:
                orders = await operation.get(PlaceOrder)
                stock = cast(Stock, cast(TracedInventory, orders.inventory).stock)

                async def wait_for_cancellation(sku, quantity):
                    entered.set()
                    await asyncio.Event().wait()

                stock.reserve = wait_for_cancellation

                async def call_orders():
                    try:
                        await orders.place("widget", 1)
                    finally:
                        assert not get_current_span().get_span_context().is_valid
                        with boundaries.enter("orders", "place"):
                            pass

                task = asyncio.create_task(call_orders())
                await entered.wait()
                task.cancel(message)
                with pytest.raises(asyncio.CancelledError) as caught:
                    await task
                assert caught.value.args[0] is message

    asyncio.run(run())
    child, parent, later = exporter.get_finished_spans()
    assert (child.name, parent.name, later.name) == (
        "inventory.reserve",
        "orders.place",
        "orders.place",
    )
    assert child.parent.span_id == parent.context.span_id and later.parent is None
    assert all(
        span.status.status_code == StatusCode.ERROR
        and span.status.description == "cancelled"
        for span in (child, parent)
    )
    assert later.status.status_code == StatusCode.UNSET
    assert all(bool(span.events) != bad_message for span in (child, parent))
    assert {
        (p.attributes["module.name"], p.attributes["outcome"]): p.value
        for p in points(reader)
    } == {
        ("inventory", "cancelled"): 1,
        ("orders", "cancelled"): 1,
        ("orders", "ok"): 1,
    }


def test_unformattable_business_error_is_preserved(telemetry):
    boundaries, exporter, reader = telemetry

    class UnformattableError(Exception):
        def __str__(self):
            raise RuntimeError("cannot format business error")

    error = UnformattableError()
    with pytest.raises(UnformattableError) as caught:
        with boundaries.enter("orders", "place"):
            raise error
    assert caught.value is error
    assert not get_current_span().get_span_context().is_valid
    with boundaries.enter("orders", "place"):
        pass
    failed, later = exporter.get_finished_spans()
    assert failed.status.status_code == StatusCode.ERROR
    assert failed.status.description == "error" and not failed.events
    assert later.parent is None and later.status.status_code == StatusCode.UNSET
    assert {
        (p.attributes["module.name"], p.attributes["outcome"]): p.value
        for p in points(reader)
    } == {
        ("orders", "error"): 1,
        ("orders", "ok"): 1,
    }

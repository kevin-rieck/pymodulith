"""Explicit, checkout-only module-boundary tracing experiment."""

import asyncio
from collections.abc import Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import Literal

from opentelemetry.metrics import Meter
from opentelemetry.trace import Status, StatusCode, Tracer

from examples.shop.composition import build_app, reporting_module
from examples.shop.contracts import Inventory, Receipt, Reporting
from examples.shop.inventory.domain import InventoryService
from examples.shop.inventory.storage import Stock
from examples.shop.orders.place_order import OrderSession, PlaceOrder
from examples.shop.resources import order_session, stock_resource
from pymodulith import Application, Module, Scope

ModuleName = Literal["orders", "inventory"]
Operation = Literal["place", "reserve", "available"]
_BOUNDARIES = {
    ("orders", "place"),
    ("inventory", "reserve"),
    ("inventory", "available"),
}
_active_module: ContextVar[ModuleName | None] = ContextVar(
    "active_module", default=None
)


class Boundaries:
    def __init__(self, tracer: Tracer, meter: Meter) -> None:
        self.tracer = tracer
        self.calls = meter.create_counter("shop.module.boundary.calls")

    @contextmanager
    def enter(self, module: ModuleName, operation: Operation) -> Generator[None]:
        if (module, operation) not in _BOUNDARIES:
            raise ValueError("unknown module boundary")
        if _active_module.get() == module:
            yield
            return
        token = _active_module.set(module)
        outcome = "ok"
        try:
            with self.tracer.start_as_current_span(
                f"{module}.{operation}",
                attributes={"module.name": module, "module.operation": operation},
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                try:
                    yield
                except BaseException as error:
                    outcome = (
                        "cancelled"
                        if isinstance(error, asyncio.CancelledError)
                        else "error"
                    )
                    span.set_status(Status(StatusCode.ERROR, outcome))
                    with suppress(BaseException):
                        span.record_exception(error)
                    raise
        finally:
            try:
                self.calls.add(1, {"module.name": module, "outcome": outcome})
            finally:
                _active_module.reset(token)


class TracedInventory(InventoryService):
    def __init__(self, stock: Stock, boundaries: Boundaries) -> None:
        super().__init__(stock)
        self.boundaries = boundaries

    async def reserve(self, sku: str, quantity: int) -> None:
        with self.boundaries.enter("inventory", "reserve"):
            await super().reserve(sku, quantity)

    async def available(self, sku: str) -> int:
        with self.boundaries.enter("inventory", "available"):
            return await super().available(sku)


class TracedOrders(PlaceOrder):
    def __init__(
        self,
        inventory: Inventory,
        reporting: Reporting,
        session: OrderSession,
        boundaries: Boundaries,
    ) -> None:
        super().__init__(inventory, reporting, session)
        self.boundaries = boundaries

    async def place(self, sku: str, quantity: int) -> Receipt:
        with self.boundaries.enter("orders", "place"):
            return await super().place(sku, quantity)


def traced_shop(
    boundaries: Boundaries, initial: dict[str, int], events: list[str]
) -> Application:
    inventory = Module("inventory")

    @inventory.resource(Stock, scope=Scope.APPLICATION)
    @contextmanager
    def stock() -> Generator[Stock]:
        with stock_resource(initial, events) as resource:
            yield resource

    @inventory.provide(Inventory, scope=Scope.APPLICATION, export=True)
    def inventory_service(stock: Stock) -> Inventory:
        return TracedInventory(stock, boundaries)

    orders = Module("orders", requires=[Inventory, Reporting])

    @orders.resource(OrderSession, scope=Scope.OPERATION, export=True)
    @contextmanager
    def session() -> Generator[OrderSession]:
        with order_session(events) as resource:
            yield resource

    @orders.provide(PlaceOrder, scope=Scope.OPERATION, export=True)
    def place_order(
        inventory: Inventory, reporting: Reporting, session: OrderSession
    ) -> PlaceOrder:
        return TracedOrders(inventory, reporting, session, boundaries)

    return build_app(inventory, reporting_module(), orders)

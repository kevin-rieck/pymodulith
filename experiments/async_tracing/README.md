# Explicit async module-boundary tracing (issue #27)

**Recommendation: keep this as a bounded experiment, not core instrumentation.**
The traced shop uses explicit subclasses of the existing Orders and Inventory
business classes, with instrumentation only on `place`, `reserve`, and
`available`. There are no automatic proxies or internal-method instrumentation.
The checkout-only composition uses the existing shop resources, reporting and
business code; constructing or resolving its providers creates no business
spans or counter measurements. The experiment is not included in the wheel.
OpenTelemetry SDK is a locked **dev** dependency, not a core runtime dependency.

## Reproduce

From the repository root, on Python 3.13 or 3.14, use a clean SDK environment
with `OTEL_*` variables unset; in particular, `OTEL_SDK_DISABLED` must not be
`true`. Other SDK settings, such as span limits and resource configuration, can
change results. The SDK tracer explicitly uses the parent-based always-on
sampler (the SDK's default without environment overrides); the tests also check
that `OTEL_TRACES_SAMPLER=always_off` does not suppress these spans.

```sh
uv sync --locked
uv run pytest -q tests/test_async_tracing.py
uv run python -m experiments.async_tracing
```

The full `uv run pytest` also runs these tests in the existing CI matrix. The
experiment uses injected tracer/meter providers rather than modifying global
OpenTelemetry configuration. A boundary creates a span named from a fixed
module/operation pair. For example `orders.place` is the parent of
`inventory.reserve`; a call within the currently active module is suppressed.
Only boundaries actually entered count: an Orders → Inventory → Orders path
would create three spans. Non-suppressed successes leave OTel status UNSET;
exceptions and asyncio cancellation set ERROR with an `error` or `cancelled`
status description. Exception event recording is best effort: if formatting or
recording fails, the original error still propagates but the event may be absent.
Context tokens are reset on every exit. Suppressed calls contribute to the
enclosing boundary's outcome, not a separate span or count. The tests cover
these semantics, provider resolution, interleaved tasks, and concurrent calls
on resolved shop services.

The counter `shop.module.boundary.calls` has only two dimensions: fixed
`module.name` (`orders` or `inventory`) and fixed `outcome` (`ok`, `error` or
`cancelled`), for at most six attribute combinations. Boundary pairs are
validated before instrumentation; request IDs, SKUs and exception messages
are never metric labels. Span attributes are also fixed module/operation names.
**Exception events do contain exception messages and stack traces**, which can
include business data (the example's out-of-stock exception includes a SKU).
Do not export these traces without a data-handling/redaction policy.

`ContextVar` values and OTel's current span are task-local snapshots: new
asyncio tasks inherit the creator's current context, and later changes do not
propagate back. A detached task spawned inside a boundary can retain an obsolete
module/span context after its parent exits; this prototype does not manage such
tasks. `asyncio.to_thread` copies context, while executor/thread APIs do not
universally propagate it; manually copied context must be managed deliberately.
No cross-process or transport propagation is provided, and pymodulith's live
scopes remain bound to their owning loop and thread. See the main README's
provider-task context and lifecycle limits. The experiment is not a general
propagation or production observability solution.

## Measured overhead

The checked-in [measurement.json](measurement.json) is the output of
`.venv/Scripts/python.exe -B -m experiments.async_tracing` using the existing
local environment with no `OTEL_*` variables set. The run used Windows 11
build 26300, an AMD Ryzen 5 3600X, CPython 3.13.14 (64-bit), OpenTelemetry SDK
1.45.3, and `ProactorEventLoop`. The starting checkout was
`3524f6172efd3c19c75b6b7779864d6048e5f46a` with uncommitted changes to
`experiments/async_tracing/__init__.py` (counter failure handling and resource
factories) and `tests/test_async_tracing.py` (regression coverage).
The benchmark source SHA-256s at run time were:

- `__init__.py`: `d0622f34707add33c2f756739a2e83142536bc0952f3969dad4e44594e63654e`
- `__main__.py`: `1e689a42192fc63e9468c42789da65a6c2bd0dc4d31c3e252b8342c1650a8b77`

Idle and power conditions were not verified, and this run was not repeated on
Python 3.14.

Seven alternating-order rounds in one process compare the **same instrumented,
pre-resolved** `orders.place` business call using no-op tracer/meter providers
(disabled) versus an SDK tracer, synchronous discard exporter, and SDK meter
with in-memory reader (enabled). Each round has 500 warmup and 5,000 timed calls;
each call enters two boundaries and clears the in-memory reporting row. Setup,
resolution, cleanup and process startup are outside the timer. The benchmark
checks receipts, operation counts, resource cleanup and two exported spans per
call when enabled. Times use `perf_counter_ns`, report batch elapsed divided by
calls, and do not subtract timer overhead. Raw round values are in the JSON.

| Mode | Median of seven round averages per call |
|---|---:|
| Disabled no-op OTel | 18.819 µs |
| Enabled SDK, synchronous discard | 103.847 µs |
| Difference | 85.028 µs (enabled/disabled 5.52×) |

This is not negligible in this tiny in-memory workload. Disabled still pays for
explicit wrappers, context and no-op API calls; it is **not** an uninstrumented
baseline. Enabled measures local SDK and synchronous discard only: no network,
collector, batching, serialization or real exporter; the metric reader is not
collected during timing, and there is no concurrency in this timing. Round averages
are not per-call latency percentiles; one warm process on one machine is not a
production latency estimate, performance gate, or evidence about other loads.

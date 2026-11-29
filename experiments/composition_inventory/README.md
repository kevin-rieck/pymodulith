# Composition inventory experiment (issue #25)

**Recommendation: retain as an experiment**, not a stable core API. The shop
[inventory and diagram](shop.md) make exported contracts and declared module
edges easy to review; the focused change test adds an unused requirement and
changes just its inventory line and one diagram edge. This is evidence from one
small example, not a general usability study.

The formatter consumes only a successfully validated `CompiledApplication`.
It sorts modules, qualified contract labels and dependencies; it looks up each
required token by identity in the plan's exports. Every `requires` declaration
is shown, even if no provider or hook uses it. Diagram arrows point from the
requiring module to the exporting module, with one edge per module pair. Node
IDs derive from names so adding an unrelated module does not renumber the graph.
No factory, resource or hook is called by formatting. The report is the
**declared composition**, not a complete Python source-import architecture;
see the separate [source-boundary experiment](../source_boundaries/README.md).

## Reproduce

From the repository root after `uv sync --locked`:

```sh
uv run python -c 'from pathlib import Path; from examples.shop.composition import build_app, inventory_module, reporting_module, orders_module; from experiments.composition_inventory import format_inventory; events = []; plan = build_app(inventory_module({"widget": 10}, events), reporting_module(), orders_module(events)).validate(); Path("experiments/composition_inventory/shop.md").write_text(format_inventory(plan), encoding="utf-8"); assert not events'
uv run pytest -q tests/test_composition_inventory.py
```

The committed `shop.md` is a checked snapshot generated from the existing shop,
not a second composition definition. Reviewers should regenerate it when the
shop declarations change. The formatter lives under `experiments/`, is not in
the wheel, and depends on the current internal plan layout; neither its output
nor the plan is a stable serialization schema.

## Metadata limits

The existing plan is sufficient for this declared inventory; no extra metadata is
needed to reproduce the shop graph. It does not say which Python source files or
imports belong to a module, explain why a requirement exists, or distinguish
unused declarations from actual provider/hook use in this view. Those facts
cannot be inferred from `requires` alone. Qualified token names are labels, not
identities: distinct class objects can share a label, so the text can be
ambiguous even though export lookup uses identity. Stable source ownership,
requirement rationale and a human-readable disambiguator would need additional
metadata or separate analysis; this experiment does not invent them. Dynamic
imports and runtime interactions are outside its scope.

from difflib import unified_diff
from pathlib import Path

from examples.shop.composition import (
    build_app,
    inventory_module,
    orders_module,
    reporting_module,
)
from experiments.composition_inventory import format_inventory
from pymodulith import Application, Module, Scope


class Contract:
    pass


def test_shop_inventory_matches_snapshot_and_is_stable():
    events = []

    def shop():
        return build_app(
            inventory_module({"widget": 10}, events),
            reporting_module(),
            orders_module(events),
        ).validate()

    plan = shop()
    inventory = format_inventory(plan)
    snapshot = Path("experiments/composition_inventory/shop.md").read_text(
        encoding="utf-8"
    )
    assert inventory == snapshot == format_inventory(plan) == format_inventory(shop())
    assert events == []


def test_declared_unused_requirement_produces_small_diff():
    def inventory(required):
        owner = Module("owner")
        owner.provide(Contract, scope=Scope.APPLICATION, export=True)(lambda: None)
        consumer = Module("consumer", requires=[Contract] if required else [])
        return format_inventory(Application("app").include(consumer, owner).validate())

    before, after = inventory(False), inventory(True)
    diff = list(unified_diff(before.splitlines(), after.splitlines(), lineterm=""))
    changes = [line for line in diff if line.startswith(("+", "-"))][2:]
    assert changes == [
        "-- None",
        "+- <code>test&#95;composition&#95;inventory.Contract</code> "
        "from <code>owner</code>",
        "+    m636f6e73756d6572 --> m6f776e6572",
    ]


def test_formatting_never_calls_factories_resources_or_lifespan():
    calls = []
    owner = Module("owner")
    consumer = Module("consumer", requires=[Contract])

    @owner.provide(Contract, scope=Scope.APPLICATION, export=True)
    def provider():
        calls.append("provider")

    @consumer.resource(int, scope=Scope.APPLICATION, export=True)
    def resource():
        calls.append("resource")

    @consumer.lifespan
    def lifespan():
        calls.append("lifespan")

    plan = Application("app").include(owner, consumer).validate()
    assert calls == []
    result = format_inventory(plan)
    assert (
        "<code>test&#95;composition&#95;inventory.Contract</code> "
        "from <code>owner</code>" in result
    )
    assert "<code>builtins.int</code>" in result
    assert calls == []


def test_registration_order_does_not_change_contract_or_edge_order():
    def inventory(reverse):
        owner = Module("owner")
        tokens = [Contract, int]
        if reverse:
            tokens.reverse()
        for token in tokens:
            owner.provide(token, scope=Scope.APPLICATION, export=True)(lambda: None)
        consumer = Module("consumer", requires=tokens)
        return format_inventory(Application("app").include(owner, consumer).validate())

    result = inventory(False)
    assert result == inventory(True)
    assert result.index("<code>builtins.int</code>") < result.index(
        "<code>test&#95;composition&#95;inventory.Contract</code>"
    )
    assert result.count("m636f6e73756d6572 --> m6f776e6572") == 1


def test_equal_labels_still_resolve_owners_by_token_identity():
    first = type("Same", (), {"__module__": "contracts"})
    second = type("Same", (), {"__module__": "contracts"})
    left, right = Module("left"), Module("right")
    left.provide(first, scope=Scope.APPLICATION, export=True)(lambda: None)
    right.provide(second, scope=Scope.APPLICATION, export=True)(lambda: None)
    consumer = Module("consumer", requires=[first, second])
    result = format_inventory(
        Application("app").include(left, right, consumer).validate()
    )
    assert "<code>contracts.Same</code> from <code>left</code>" in result
    assert "<code>contracts.Same</code> from <code>right</code>" in result


def test_empty_composition_has_no_invalid_empty_diagram():
    result = format_inventory(Application("empty").validate())
    assert "No modules to diagram.\n" in result
    assert "```mermaid" not in result


def test_markdown_delimiters_are_encoded_in_names_and_token_labels():
    app_name = "app_*em*_`tick`[link](url)![img](url)\\*~~gone~~<&"
    owner_name = "*owner*_[x](y)\\`z`"
    token = type(
        "*Token*_[link](url)![img](url)\\`tick`<&", (), {"__module__": "pkg_name"}
    )
    owner = Module(owner_name)
    owner.provide(token, scope=Scope.APPLICATION, export=True)(lambda: None)
    consumer = Module("consumer", requires=[token])
    result = format_inventory(Application(app_name).include(owner, consumer).validate())

    app_label = (
        "app&#95;&#42;em&#42;&#95;&#96;tick&#96;&#91;link&#93;(url)"
        "&#33;&#91;img&#93;(url)&#92;&#42;&#126;&#126;gone&#126;&#126;&lt;&amp;"
    )
    owner_label = "&#42;owner&#42;&#95;&#91;x&#93;(y)&#92;&#96;z&#96;"
    token_label = (
        "pkg&#95;name.&#42;Token&#42;&#95;&#91;link&#93;(url)"
        "&#33;&#91;img&#93;(url)&#92;&#96;tick&#96;&lt;&amp;"
    )
    assert f"# Composition inventory: <code>{app_label}</code>" in result
    assert f"### <code>{owner_label}</code>" in result
    assert f"- <code>{token_label}</code>" in result
    assert f"- <code>{token_label}</code> from <code>{owner_label}</code>" in result


def test_order_and_special_names_are_safe():
    odd = 'a"#`<\n'
    token = type('Contract"`<', (), {"__module__": "odd&module"})

    def inventory(reverse):
        owner = Module(odd)
        owner.provide(token, scope=Scope.APPLICATION, export=True)(lambda: None)
        consumer = Module("consumer", requires=[token])
        modules = [owner, consumer]
        if reverse:
            modules.reverse()
        return format_inventory(Application("app<\n").include(*modules).validate())

    result = inventory(False)
    assert result == inventory(True)
    assert "<code>app&lt;&#10;</code>" in result
    assert "<code>odd&amp;module.Contract&quot;&#96;&lt;</code>" in result
    assert 'm612223603c0a["a#34;#35;#96;#60;#10;"]' in result
    assert result.count("```") == 2

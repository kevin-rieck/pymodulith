# Composition inventory: <code>shop</code>

This is the declared composition, not a complete Python source-import architecture.

## Modules

### <code>inventory</code>

Exports:
- <code>examples.shop.contracts.Inventory</code>

Declared dependencies:
- None

### <code>orders</code>

Exports:
- <code>examples.shop.orders.place&#95;order.OrderSession</code>
- <code>examples.shop.orders.place&#95;order.PlaceOrder</code>

Declared dependencies:
- <code>examples.shop.contracts.Inventory</code> from <code>inventory</code>
- <code>examples.shop.contracts.Reporting</code> from <code>reporting</code>

### <code>reporting</code>

Exports:
- <code>examples.shop.contracts.Reporting</code>

Declared dependencies:
- None

## Declared module dependencies

Arrows point from consumer to owner.

```mermaid
flowchart LR
    m696e76656e746f7279["inventory"]
    m6f7264657273["orders"]
    m7265706f7274696e67["reporting"]
    m6f7264657273 --> m696e76656e746f7279
    m6f7264657273 --> m7265706f7274696e67
```

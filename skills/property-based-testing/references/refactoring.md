# Refactoring to Expose a Property

"This code has no algebraic shape" is often a fact about how the code is *arranged* rather than about what it does.
A function that mixes a pure calculation with a database write may have a property without a convenient seam for asserting it.

A rearrangement can expose a property or make an existing assertion easier to understand.
For example, returning a sorted list can make a test clearer even though a test can already observe the in-place result.
That clarity is a real benefit, but changing the API may disrupt callers; an extra abstraction can also add complexity and maintenance.
An existing observation path can provide the same evidence without those costs.

Choose a rearrangement in light of the requested contract and authorized scope.
When production changes are outside that scope, suggest the refactor and explain its benefit instead.

## 1. Extract the pure core

Separate I/O at the edges from calculation in the middle, then assert against the calculation.

```python
# Before: the arithmetic is real but unreachable without a database
def process_order(order_id: str) -> None:
    order = db.fetch(order_id)
    total = apply_discount(order, calculate_discount(order))
    db.save(order_id, total)

# After: the pure core takes arguments and returns a value
def order_total(order: Order, rules: DiscountRules) -> Decimal:
    return apply_discount(order, calculate_discount(order, rules))

def process_order(order_id: str) -> None:
    order = db.fetch(order_id)
    db.save(order_id, order_total(order, get_discount_rules()))
```

`order_total` now supports invariants (never negative, never above the undiscounted total), monotonicity in the discount rate, and an oracle against a reference calculation.
A mocked `db` can check that `process_order` passes the calculated total to the database; it cannot establish that the real database saves it correctly.

The same move can separate construction of a message, request, or query from its delivery.
Test construction directly when its content is the concern; a delivery double can check what is sent, while actual delivery behavior needs a test through the real delivery path.

## 2. Add the missing inverse

A one-way operation has no roundtrip by definition. Sometimes the inverse is worth
having in production anyway, and sometimes it is worth having *only* for the test — say
which.

```python
def encode_message(msg: dict) -> bytes: ...
def decode_message(data: bytes) -> dict: ...   # unlocks decode(encode(x)) == x
```

An independent test-only decoder can check preservation without adding a new
production API. Pair roundtrip with a real consumer or a reference format when
interoperability matters: mutually wrong implementations can agree.

## 3. Structured representation plus a renderer

If an existing parser or native consumer can inspect the constructed string, test through it first.
A separate structure can expose a needed property or make assertions clearer, but also adds an abstraction to maintain.
Weigh that benefit against testing through the existing interface and the cost of changing production code.

```python
# Before
def build_query(table: str, filters: dict) -> str:
    q = f"SELECT * FROM {table}"
    ...

# After
@dataclass
class Query:
    table: str
    filters: dict

def render(q: Query) -> str: ...
def parse(sql: str) -> Query: ...   # now render/parse is a roundtrip
```

This is pattern 2 wearing different clothes, and it is where escaping bugs live: a roundtrip over generated filter values can uncover quoting combinations omitted by the selected examples.

## 4. Return a value instead of mutating

Snapshot the input before an in-place mutation, then compare before and after.
A returned value may simplify a test, but mutation alone does not require an API change.

```python
def sort_tasks(tasks: list[Task]) -> None: ...      # snapshot before calling
def sorted_tasks(tasks: list[Task]) -> list[Task]:  # returns a value for the same checks
    ...                                             # (sorted, permutation, idempotence, length)
```

If the mutating signature has to stay, a wrapper that copies and returns is enough for
the test to have something to hold.

## 5. Inject the dependency

An isolated fixture may vary the global, module constant, or environment through the existing interface.
When it reaches the required input classes, it can avoid a production change.
Injection can expose input classes that interface cannot safely reach, or make tests clearer; weigh that benefit against changing the interface.

```python
def validate(data: str) -> bool:          return len(data) <= CONFIG.max_length
def validate(data: str, max_len: int):    return len(data) <= max_len
```

When injection is needed, parameterising the bound lets a generator drive `max_len` to 0, to 1, and to the maximum representable value.
Choose these boundaries from the validator's contract.

## When not to suggest this

- **The rearrangement adds little benefit.** If malformed bytes already reach a decoder through its public input,
  a generated check for documented rejection rather than internal exceptions needs no production rearrangement.
  No-crash behavior can be part of the requested contract.
  A clearer test can also justify a change even when it exposes no new property; weigh that clarity against the cost of the rearrangement, not a universal ranking of property names.
- **The module needs wholesale restructuring.** Say that once, plainly. Twenty
  individually-reasonable suggestions on one file is noise, and it reads as a rewrite
  request rather than a testing recommendation.
- **The refactor breaks a public API.** Flag it as breaking and offer the
  backwards-compatible version, even when the clean version is obviously nicer.
- **Existing tests cover the code.** Run them after any refactor and say you did.
  "Enabled a property test and broke two example tests" is not progress.

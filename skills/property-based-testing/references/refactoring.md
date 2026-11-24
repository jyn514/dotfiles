# Refactoring to Expose a Property

"This code has no algebraic shape" is often a fact about how the code is *arranged*
rather than about what it does. A function that mixes a pure calculation with a database
write has a property; it just does not have a seam to assert it through. These are possible rearrangements; choose the smallest one justified by the
requested contract.

Suggest the refactor, name the property it unlocks, and let the author decide. A change
to production code to make a test possible is their call, not yours — the same rule that
governs adding a PBT dependency at all.

## 1. Extract the pure core

The highest-value one by a wide margin, and the reason most "untestable" code is
testable. I/O at the edges, calculation in the middle, assert against the middle.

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

`order_total` now supports invariants (never negative, never above the undiscounted
total), monotonicity in the discount rate, and an oracle against a reference
calculation. `process_order` keeps example tests with a mocked `db`, which is the right
tool for a two-line wrapper.

The same move applies to anything whose observable is a side effect: build the message,
the request, the query object — then send it. Construction is testable; delivery is
mocked.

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

If an existing parser or native consumer can inspect the constructed string, test
through it first. Split structure from rendering only when that exposes a needed
property and is within the authorized production scope.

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

This is pattern 2 wearing different clothes, and it is where escaping bugs live: a
roundtrip over generated filter values finds quoting errors that no hand-written example
will.

## 4. Return a value instead of mutating

Snapshot the input before an in-place mutation, then compare before and after.
A returned value may simplify a test, but mutation alone does not require an API change.

```python
def sort_tasks(tasks: list[Task]) -> None: ...      # snapshot before calling
def sorted_tasks(tasks: list[Task]) -> list[Task]:  # unlocks is_sorted, permutation,
    ...                                             # idempotence, length preservation
```

If the mutating signature has to stay, a wrapper that copies and returns is enough for
the test to have something to hold.

## 5. Inject the dependency

First check whether an isolated fixture can vary the global, module constant, or environment through the existing interface.
Use that path when it reaches the required input classes without changing production code.
Suggest injection when the existing interface cannot safely vary the dependency and a parameter would expose the required property.

```python
def validate(data: str) -> bool:          return len(data) <= CONFIG.max_length
def validate(data: str, max_len: int):    return len(data) <= max_len
```

When injection is needed, parameterising the bound lets a generator drive `max_len` to 0, to 1, and to the maximum representable value.
Choose these boundaries from the validator's contract.

## When not to suggest this

- **The rearrangement adds little useful evidence.** If malformed bytes already reach a decoder through its public input,
  a generated check for documented rejection rather than internal exceptions needs no production rearrangement.
  No-crash behavior can be part of the requested contract; judge the proposed change by the additional property it exposes,
  not a universal ranking of property names.
- **The module needs wholesale restructuring.** Say that once, plainly. Twenty
  individually-reasonable suggestions on one file is noise, and it reads as a rewrite
  request rather than a testing recommendation.
- **The refactor breaks a public API.** Flag it as breaking and offer the
  backwards-compatible version, even when the clean version is obviously nicer.
- **Existing tests cover the code.** Run them after any refactor and say you did.
  "Enabled a property test and broke two example tests" is not progress.

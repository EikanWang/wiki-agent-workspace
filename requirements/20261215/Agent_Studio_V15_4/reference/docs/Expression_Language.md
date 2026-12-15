# Local Skill expressions

The offline workbench runs a small, deterministic expression language. Each Skill declares its named parameters and one expression per output. Bind the same Skill through a Single Agent at any number of sites. Change the wiring to change the data it sees.

## Build a reusable operation

1. Define a Skill called **Adjust** with parameters `amount` and `factor`.
2. Declare two output ports. Set `adjusted` to `round(amount * factor, 2)` and `changed` to `amount * factor !== amount`.
3. Bind a Single Agent to the Skill. At its first site, map numeric source values 12 and 1.5 to `amount` and `factor`. Inspect the result. Expect `{"adjusted":18,"changed":true}`.
4. Add a second call of that Agent. Wire the first call's `adjusted` output to `amount` and a constant 2 to `factor`. Expect 36 and true. The same definition computed both results.
5. Add the assertion `adjusted <= 30` at the second site. Inspect the failed check and follow its input back to the first call. Change the second factor to 1.25 in the editable graph. A new run should return 22.5 and pass that assertion.

Output expressions execute independently against the same input bindings. To consume another output, connect it through a new call or another node.

## Which names are visible?

| Location | Available names | Required result |
|---|---|---|
| Skill output | Declared input parameters | One JSON value |
| Branch decision | Local mapped input port names | Boolean. True selects yes. False selects no. |
| Loop exit condition | Return fields of the current body invocation | Boolean. True exits. False asks for another Round within budget. |
| Assertion | Published output ports of the selected node | Boolean. False records a failed check. |

An expression cannot see unbound project data, host APIs, the caller's hidden state or a sibling's memory. To use a value from another scope, pass it through a declared port. To retain a value across Rounds, configure a Loop carry binding. If a port is named `true`, `false` or `null`, use an explicit reference such as `port("true")`. The argument must be a literal bound name. A built-in name such as `sum` can also serve as a parameter when written without parentheses.

## Syntax

| Form | Example | Behavior |
|---|---|---|
| Literals | `3.5`, `-2e3`, `true`, `null`, `"ready"`, `'ok'` | Finite numbers, booleans, null and text with JSON escapes or an escaped single quote |
| Lists and records | `[a, b]`, `{value: a, "display label": label}` | Distinct keys. No trailing commas. |
| Selection | `record.label`, `record["display label"]`, `rows[index].count` | Own record fields and zero-based integer list indexes |
| Arithmetic | `(amount + 1) * 2`, `score / 5`, `index % 2`, `-delta` | Numeric operands. Addition also joins two strings. |
| Comparison | `amount <= limit`, `x > 0`, `x >= y`, `x < y` | Numeric operands |
| Equality | `a === b`, `a !== b` | Structural, type-sensitive equality, including lists and records. Shorter aliases `==` and `!=` behave identically. |
| Logic | `!done`, `ok && valid`, `ready \|\| fallback` | Boolean operands with short-circuit evaluation |
| Conditional | `contains(r, "label") ? r.label : "unknown"` | Evaluates only the chosen arm. Preflight still checks names in both arms. |

Precedence from highest to lowest is selection, unary operators, multiplicative arithmetic, additive arithmetic, ordering, equality, logical AND, logical OR and conditional. Parentheses override precedence. No assignments, ambient identifiers, custom functions, method calls or executable JavaScript are available.

## Built-ins

| Function | Example | Result |
|---|---|---|
| Minimum and maximum | `min(4, 2, 7)`, `max([4, 2, 7])` | 2 and 7. Supply one nonempty numeric list or numeric arguments. |
| Sum | `sum([4, 2, 7])` | 13. An empty list totals zero. |
| Absolute value | `abs(-4)` | 4 |
| Rounding | `round(12.346, 2)` | 12.35. Optional digits range from 0 through 12. Halfway values round toward positive infinity. |
| Length | `len("blue")`, `len([1, 2])`, `len({id: 3})` | 4 Unicode code points, 2 elements and 1 own field |
| Letter case | `lower("AB")`, `upper("cd")` | `"ab"` and `"CD"` |
| Membership | `contains("abc", "bc")`, `contains([1, 2], 2)`, `contains({id: 3}, "id")` | All true. Tests a text substring, list element or record key. |
| Concatenation | `concat("Count ", 4)`, `concat([1], [2, 3])` | `"Count 4"` and `[1, 2, 3]`. Use either scalars or lists throughout a call. |

The local evaluator uses binary floating-point arithmetic. Choose application-specific numeric rules for domains requiring exact decimal calculations.

## Failure semantics and limits

- `Expr.check(source, names)` validates syntax, allowed names, function arity and static field restrictions. `Expr.run(source, bindings)` checks values at execution and returns a detached JSON result. Both throw on invalid input.
- Missing fields, non-Boolean conditions, impossible indexes, type mismatches, division by zero and nonfinite numbers cause errors. Guard optional record fields with `contains`. An explicit null value differs from an absent field.
- The identifiers and object keys `__proto__`, `constructor` and `prototype` are reserved. Use plain JSON data. Unpaired surrogates, accessors and sparse arrays have no supported representation.
- A source expression is limited to 4,096 UTF-16 units and 1,024 tokens. Parsing permits 64 nesting levels and execution permits 128 expression-tree levels. Each input envelope and result is limited to 32,768 JSON values, 64 levels and 262,144 UTF-16 units across text and field names. A separate work counter bounds intermediate expansion. These are local demonstration limits.
- The language provides reproducible, computation-only Skills. Live model adapters, tool authorization, operational isolation and durable retries require their own application controls.

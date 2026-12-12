# TLA+ specs

`Protocol.tla` models bamboo's direct request/reply over `Channel.tla`, a
channel that may reorder, lose and duplicate messages. `MCLibby.tla` defines
bounded scenarios; each `.cfg` model checks one of them.

| Model | Checks |
|---|---|
| `Safety` | Over a lossy, duplicating channel, every call returns by its deadline with its callee's answer or none |
| `Reliable` | Concurrent calls to live peers are all answered |
| `NestedCall` | Reproduces: a handler's call to another peer always times out, since the handler holds the rx thread that would receive the ACK |
| `SlowHandler` | Reproduces: a handler slower than half the timeout returns `delivered` with no answer |
| `BusyRx` | Reproduces: a peer's handlers delay the replies to its own calls past their window |

Run one with Java 11 or newer and [tla2tools.jar](https://github.com/tlaplus/tlaplus/releases):

```bash
TLA2TOOLS=/path/to/tla2tools.jar tla/tlc.sh Safety.cfg
```

Passing an invariant name (`tla/tlc.sh NestedCall.cfg NoTimeout`) succeeds only
if TLC finds that invariant violated. Once a fix lands, drop the name from the
model's CI entry and the model checks the fix.

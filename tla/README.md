# TLA+ specs

`Protocol.tla` models bamboo's direct request/reply over `Channel.tla`, a
channel that may reorder, lose and duplicate messages. `RabbitMQ.tla`,
`Zmq.tla` and `CycloneDds.tla` model how each transport routes a message to
the processes holding a wire id (`Transport.tla` holds what they share), and
each refines `Channel`, so what `Protocol` proves over `Channel` holds on
every transport.

Each `<Spec>_<Model>.cfg` model checks one bounded scenario from
`MC<Spec>.tla`.

| Model | Checks |
|---|---|
| `Protocol_Safety` | Over a lossy, duplicating channel, every call returns by its deadline with its callee's answer or none |
| `Protocol_Reliable` | Concurrent calls to live peers are all answered |
| `Protocol_NestedCall` | Reproduces: a handler's call to another peer always times out, since the handler holds the rx thread that would receive the ACK |
| `Protocol_SlowHandler` | Reproduces: a handler slower than half the timeout returns `delivered` with no answer |
| `Protocol_BusyRx` | Reproduces: a peer's handlers delay the replies to its own calls past their window |
| `<Transport>_Unique` | With unique wire ids, the transport refines `Channel`, delivers only to the addressee, hands each request to one process and each reply to its requester |
| `RabbitMQ_DupId` | Reproduces: the second process with a wire id loses the exclusive queue and never receives, so replies to its calls reach the first |
| `Zmq_DupId` | Reproduces: replies to the second process with a wire id go to the address book's endpoint for that id, the first process |
| `CycloneDds_DupId` | Reproduces: both processes with a wire id read its partition, so both handle each request and receive each reply |

## Trace validation

`ProtocolTrace.tla` checks that a real run is a behaviour of `Protocol`.
`tests/test_protocol_trace.py` records one on each transport through
bamboo's `Protocol.observer`, and `trace2tla.py` turns the NDJSON into
`MCProtocolTrace.tla`:

```bash
LIBBY_TRACE_DIR=/tmp python -m unittest tests.test_protocol_trace
python tla/trace2tla.py /tmp/zmq.ndjson > tla/MCProtocolTrace.tla
TLA2TOOLS=/path/to/tla2tools.jar tla/tlc.sh ProtocolTrace_Replay.cfg TraceIncomplete
```

The RabbitMQ case needs a broker at `amqp://localhost` and the Cyclone DDS
case the `cyclonedds` extra; each skips without them.

TLC finding `TraceIncomplete` violated means some behaviour accepts the whole
trace. CI also replays the trace with one result flipped (`--tamper`) and
expects no behaviour to accept it.

## Running TLC

Run one with Java 11 or newer and [tla2tools.jar](https://github.com/tlaplus/tlaplus/releases):

```bash
TLA2TOOLS=/path/to/tla2tools.jar tla/tlc.sh Protocol_Safety.cfg
```

Passing an invariant name (`tla/tlc.sh Protocol_NestedCall.cfg NoTimeout`)
succeeds only if TLC finds that invariant violated. Once a fix lands, drop
the name from the model's CI entry and the model checks the fix.

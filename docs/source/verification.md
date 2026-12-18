# Formal verification

`tla/` in the repository holds [TLA+](https://lamport.azurewebsites.net/tla/tla.html)
specs of bamboo's request/reply protocol and of libby's three transports. The
TLC model checker explores every interleaving of a few peers and messages
in each bounded scenario, and a GitHub Action runs it on every PR that
touches the specs or the transports, and nightly, since bamboo is pinned at
`main`.

## What is checked

- `Protocol.tla` models a call: the caller waits `timeout_s` for the ACK
  and a further `timeout_s / 2` for the reply, and each peer handles frames
  and runs request handlers on one rx thread. Over a channel that may
  reorder, lose and duplicate messages, every call returns by its deadline
  and an answer always comes from the peer that was called.
- `RabbitMQ.tla`, `Zmq.tla` and `CycloneDds.tla` model how each transport
  routes a message to the processes holding a wire id. With unique wire ids,
  each delivers only to the addressee, hands a request to one process and a
  reply to the requester, and refines that channel, so what holds for the
  protocol holds on every transport.

The full list of models is in
[tla/README.md](https://github.com/CaltechOpticalObservatories/libby/blob/main/tla/README.md).

## What it found

Some models reproduce known behaviour rather than prove its absence. CI keeps
them passing only while TLC still finds the violation, so a fix shows up as
a failing job that is then switched to a check.

- **A call from inside a handler times out.** The handler holds the rx thread
  that would receive the ACK, so a handler must not wait for a call of its
  own.
- **A slow handler loses its answer.** A handler that takes longer than half
  the caller's timeout is ACKed but its reply arrives after the caller stopped
  waiting.
- **A busy daemon misses its own replies.** Replies to a daemon's own calls
  wait behind the handlers queued on its rx thread.
- **Two processes with one wire id misbehave on every transport.** Over
  RabbitMQ the second one never receives; over ZMQ replies to its calls reach
  the first; over Cyclone DDS both handle every request and both receive
  every reply. Give each process its own `peer_id`.

## Running a model

With Java 11 or newer and
[tla2tools.jar](https://github.com/tlaplus/tlaplus/releases):

```bash
TLA2TOOLS=/path/to/tla2tools.jar tla/tlc.sh Protocol_Safety.cfg
```

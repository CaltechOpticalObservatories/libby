# Libby

Libby is a tiny messaging library built on [Bamboo](https://github.com/CaltechOpticalObservatories/bamboo)
with pluggable transports (ZMQ, RabbitMQ or Cyclone DDS). It gives you:

- **Keywords** — typed, named values (`show` / `modify`) served over RPC, with
  a registry, auto-generated `keys.list` / `keys.describe` / `keys.read`
  services, and CLI coercion.
- **`LibbyDaemon`** — a base class for peers: lifecycle, RPC handlers, and
  pub/sub, in a few overrides.
- **`Client`** — a long-lived, in-process handle for reading and writing
  keywords from scripts, and for blocking on a keyword condition with
  `wait_for` (libby's `ktl.waitFor`).
- **Keygrabber**: a daemon that polls keywords from other peers and writes them
  to a time-series database for dashboarding.
- **Keyheader**: a daemon that answers FITS header segments for a moment from
  the values the keygrabber stored.
- **Telemetry**: optional OpenTelemetry traces and metrics for every request.
- **`libby` CLI** — a command-line front end for keyword peers
  (`show` / `modify` / `list` / `describe` / `waitfor`), with TAB completion
  and wildcard listing to find which peers are up.

```{toctree}
:maxdepth: 2
:hidden:

installation
keywords
client
cli
daemon
transports
verification
keygrabber
keyheader
telemetry
releasing
api/index
```

## Where to start

- New to the package? Start with {doc}`installation`.
- Building a peer that serves keywords? Read {doc}`keywords` then {doc}`daemon`.
- Picking between RabbitMQ and Cyclone DDS? Read {doc}`transports`.
- Wondering what the TLA+ specs prove, and which pitfalls they found? Read {doc}`verification`.
- Writing a script or tool that talks to peers? Read {doc}`client`.
- Poking at peers interactively? Read {doc}`cli`.
- Recording keywords for Grafana? Read {doc}`keygrabber`.
- Writing instrument state into FITS headers? Read {doc}`keyheader`.
- Tracing requests across peers? Read {doc}`telemetry`.
- Looking for a specific class or function? See {doc}`api/index`.

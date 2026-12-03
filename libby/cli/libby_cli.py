"""Libby CLI — show/modify keywords on libby peers, plus raw req/sub."""
# PYTHON_ARGCOMPLETE_OK
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import shlex
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import argcomplete
from argcomplete.shell_integration import shellcode

from libby import telemetry
from libby.cli.completion import (
    CompletionCache,
    Listings,
    address_candidates,
    cached_listings,
    list_candidates,
    peer_candidates,
)
from libby.config_resolve import (
    DEFAULT_BIND,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DDS_DOMAIN,
    DEFAULT_RABBITMQ_URL,
    RABBITMQ_URL_ENV,
    TRANSPORTS,
    load_cli_config,
    resolve_address_book,
    resolve_dds_config,
    resolve_dds_domain,
    resolve_rabbitmq_url,
    resolve_transport,
)
from libby.client import DEFAULT_BROADCAST_TIMEOUT_S, DEFAULT_POLL_S, Client, WaitResult
from libby.errors import KeywordError, LibbyError
from libby.expression import parse_comparison
from libby.libby import Libby
from libby.naming import coerce_value, parse_address_pattern, parse_keyword, peer_id
from libby.response import unwrap

DEFAULT_SELF_ID = "cli"
CLI_SERVICE_NAME = "libby-cli"
# Bound the exit flush, so a down collector cannot stall every command
CLI_EXPORT_TIMEOUT_S = 1.0
DEFAULT_TIMEOUT_S = 3.0

DEFAULT_LOG_FILE = Path.home() / ".libby" / "cli.log"
DEFAULT_LOG_LEVEL = "WARNING"

# waitfor's own exit code: the reads worked, the condition never came true.
# Distinct from 2 (error) so a script can tell the two apart.
RC_WAIT_TIMEOUT = 4

# Triage log — separate from stdout/stderr, which remain reserved for
# command output (including machine-parseable --json). Off by default
# beyond WARNING so normal use stays quiet; --log-level/-v turn it up.
logger = logging.getLogger("libby.cli")


def _redact_url(url: Optional[str]) -> Optional[str]:
    """Mask userinfo (e.g. amqp://user:pass@host) before it hits the log."""
    if not url:
        return url
    try:
        parsed = urlsplit(url)
        if not (parsed.username or parsed.password):
            return url
        netloc = parsed.hostname or ""
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"
        return urlunsplit(parsed._replace(netloc=f"***:***@{netloc}"))
    except Exception:
        return "***"


def _redact_argv(argv: List[str]) -> List[str]:
    """Mask ``--rabbitmq-url``'s value before argv is logged verbatim."""
    out: List[str] = []
    take_next = False
    for tok in argv:
        if take_next:
            out.append(_redact_url(tok))
            take_next = False
        elif tok == "--rabbitmq-url":
            out.append(tok)
            take_next = True
        elif tok.startswith("--rabbitmq-url="):
            _, _, val = tok.partition("=")
            out.append(f"--rabbitmq-url={_redact_url(val)}")
        else:
            out.append(tok)
    return out


def _setup_logging(namespace: argparse.Namespace, config: Dict[str, Any]) -> None:
    """Configure the triage log."""
    raw = config.get("logging")
    raw = raw if isinstance(raw, dict) else {}

    level_name = str(namespace.log_level or raw.get("level") or DEFAULT_LOG_LEVEL).upper()
    level = getattr(logging, level_name, logging.WARNING)

    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    log_file = Path(namespace.log_file or raw.get("file") or DEFAULT_LOG_FILE).expanduser()
    file_handler = next(
        (h for h in logger.handlers if getattr(h, "_libby_cli_handler", False)), None
    )
    if file_handler is None:
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                str(log_file), maxBytes=1_000_000, backupCount=3,
            )
        except OSError:
            file_handler = logging.NullHandler()
        file_handler.setFormatter(telemetry.TraceContextFormatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        ))
        setattr(file_handler, "_libby_cli_handler", True)
        logger.addHandler(file_handler)
    file_handler.setLevel(level)

    if namespace.verbose and not any(
        getattr(h, "_libby_cli_console", False) for h in logger.handlers
    ):
        console = logging.StreamHandler(sys.stderr)
        console.setLevel(logging.DEBUG)
        console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        setattr(console, "_libby_cli_console", True)
        logger.addHandler(console)


def _mk_libby(namespace: argparse.Namespace, config: Dict[str, Any]) -> Libby:
    transport = resolve_transport(namespace.transport, config)
    self_id = namespace.self_id or DEFAULT_SELF_ID
    if transport == "rabbitmq":
        url = resolve_rabbitmq_url(namespace.rabbitmq_url, config)
        logger.debug(
            "connect self_id=%s transport=rabbitmq url=%s", self_id, _redact_url(url)
        )
        return Libby.rabbitmq(
            self_id=self_id,
            rabbitmq_url=url,
            keys=[],
        )
    if transport == "cyclonedds":
        domain_id = resolve_dds_domain(namespace.dds_domain, config)
        logger.debug(
            "connect self_id=%s transport=cyclonedds domain=%d", self_id, domain_id
        )
        return Libby.cyclonedds(
            self_id=self_id,
            keys=[],
            domain_id=domain_id,
            dds_config=resolve_dds_config(namespace.dds_config, config),
        )
    address_book = resolve_address_book(config, namespace.addr)
    bind = namespace.bind or DEFAULT_BIND
    logger.debug(
        "connect self_id=%s transport=zmq bind=%s peers=%d",
        self_id, bind, len(address_book),
    )
    return Libby.zmq(
        self_id=self_id,
        bind=bind,
        address_book=address_book,
        keys=[],
        callback=None,
        discover=True,
        discover_interval_s=2.0,
        hello_on_start=True,
    )


def _fmt_value(value: Any) -> Any:
    """Render a keyword value for text output: dicts as compact JSON, so a
    shown value can be pasted back into ``modify``; everything else as is."""
    if isinstance(value, dict):
        return json.dumps(value, separators=(", ", ": "))
    return value


def _emit_one(qualified: str, resp: Dict[str, Any], *, as_json: bool) -> int:
    """Print one keyword response. Return exit code (0 ok, 2 error)."""
    if not isinstance(resp, dict):
        return _emit_error(qualified, f"unexpected response: {resp}", as_json=as_json)
    if as_json:
        out = {"qualified": qualified, **resp}
        print(json.dumps(out, indent=2))
        return 0 if resp.get("ok") else 2
    if not resp.get("ok"):
        print(f"libby: {qualified}: {resp.get('error', 'unknown error')}", file=sys.stderr)
        return 2
    value = resp.get("value")
    units = resp.get("units")
    if units:
        print(f"{qualified} = {_fmt_value(value)} {units}")
    else:
        print(f"{qualified} = {_fmt_value(value)}")
    return 0


def _emit_many(rows: List[Tuple[str, Dict[str, Any]]], *, as_json: bool) -> int:
    """Print many keyword responses (show wildcard). Return exit code."""
    if as_json:
        out = [{"qualified": qualified, **resp} for qualified, resp in rows]
        print(json.dumps(out, indent=2))
        return 0 if all(r.get("ok") for _, r in rows) else 2
    width = max(len(qualified) for qualified, _ in rows)
    rc = 0
    for qualified, resp in rows:
        if not resp.get("ok"):
            print(f"{qualified:<{width}}  <error: {resp.get('error', 'unknown')}>")
            rc = 2
            continue
        value = resp.get("value")
        units = resp.get("units")
        if units:
            print(f"{qualified:<{width}} = {_fmt_value(value)} {units}")
        else:
            print(f"{qualified:<{width}} = {_fmt_value(value)}")
    return rc


def _emit_list(qualified_names: List[str], *, as_json: bool) -> int:
    """Print a list of qualified keyword names."""
    if as_json:
        print(json.dumps(qualified_names, indent=2))
    else:
        for name in qualified_names:
            print(name)
    return 0


def _emit_error(qualified: Optional[str], message: str, *, as_json: bool) -> int:
    """Emit an error. JSON: object on stdout. Text: 'libby: ...' on stderr."""
    logger.warning("error qualified=%s message=%s", qualified, message)
    if as_json:
        out: Dict[str, Any] = {"ok": False, "error": message}
        if qualified:
            out["qualified"] = qualified
        print(json.dumps(out, indent=2))
    else:
        prefix = f"libby: {qualified}: " if qualified else "libby: "
        print(f"{prefix}{message}", file=sys.stderr)
    return 2


def _emit_describe(qualified: str, resp: Dict[str, Any], *, as_json: bool) -> int:
    """Render keys.describe output."""
    if as_json:
        out = {"qualified": qualified, **resp}
        print(json.dumps(out, indent=2))
        return 0
    fields = [
        ("type",        resp.get("type")),
        ("readonly",    resp.get("readonly")),
        ("writeonly",   resp.get("writeonly")),
        ("nullable",    resp.get("nullable")),
        ("units",       resp.get("units")),
        ("choices",     ", ".join(resp["choices"]) if resp.get("choices") else None),
        ("timeout_s",   resp.get("timeout_s")),
        ("description", resp.get("description")),
    ]
    visible = [(k, v) for k, v in fields if v is not None and v != ""]
    print(f"{qualified}:")
    if visible:
        width = max(len(k) for k, _ in visible)
        for key, value in visible:
            print(f"  {key:<{width}}  {value}")
    schema = resp.get("fields")
    if isinstance(schema, dict) and schema:
        print("  fields:")
        for line in _fmt_schema(schema):
            print(f"    {line}")
    return 0


def _fmt_schema(schema: Dict[str, Any]) -> List[str]:
    """Lay out a dict keyword's ``fields`` as aligned columns: name, type,
    required/optional (and nullable), units, description."""
    rows = []
    for name, spec in schema.items():
        spec = spec if isinstance(spec, dict) else {}
        need = "required" if spec.get("required", True) else "optional"
        if spec.get("nullable"):
            need += ", nullable"
        rows.append([str(name), str(spec.get("type", "?")), need,
                     str(spec.get("units") or ""), str(spec.get("description") or "")])
    # Drop a column no field fills (often units or description), then align
    columns = [i for i in range(len(rows[0])) if any(row[i] for row in rows)]
    widths = {i: max(len(row[i]) for row in rows) for i in columns}
    return ["  ".join(row[i].ljust(widths[i]) for i in columns).rstrip() for row in rows]


def _fmt_elapsed(seconds: float) -> str:
    """Format a wait duration. Sub-second waits get a second decimal, so a
    0.05s wait doesn't round to '0.1s' and look like it overran its timeout."""
    return f"{seconds:.2f}s" if seconds < 1 else f"{seconds:.1f}s"


def _emit_wait(expression: str, result: WaitResult, *, as_json: bool) -> int:
    """Render a waitfor outcome. Return exit code (0 satisfied, 4 timed out)."""
    if as_json:
        print(json.dumps({
            "ok":        True,
            "expression": expression,
            "satisfied": result.satisfied,
            "qualified": result.address,
            "value":     result.value,
            "elapsed_s": round(result.elapsed_s, 3),
            "polls":     result.polls,
        }, indent=2))
        return 0 if result.satisfied else RC_WAIT_TIMEOUT
    if result.satisfied:
        print(f"{result.address} = {_fmt_value(result.value)} "
              f"(satisfied after {_fmt_elapsed(result.elapsed_s)})")
        return 0
    print(f"libby: {expression}: still false after "
          f"{_fmt_elapsed(result.elapsed_s)}; "
          f"{result.address} = {_fmt_value(result.value)}", file=sys.stderr)
    return RC_WAIT_TIMEOUT


def _modify_timeout(client: Client, qualified: str, user_timeout: Optional[float]) -> float:
    """Resolve the timeout for a modify call.

    Precedence: ``--timeout`` flag → ``timeout_s`` from the keyword's
    describe metadata → ``DEFAULT_TIMEOUT_S``.
    """
    if user_timeout is not None:
        return user_timeout
    try:
        described = client.describe(qualified, timeout_s=DEFAULT_TIMEOUT_S).get("timeout_s")
        if described is not None:
            return float(described)
    except (LibbyError, ValueError, TypeError):
        # Best-effort: an unreadable or non-numeric timeout_s just falls back
        pass
    return DEFAULT_TIMEOUT_S


def _peel(envelope: Any) -> Dict[str, Any]:
    """Non-raising unwrap for the renderer: failures become an
    ``{"ok": False, "error": ...}`` dict so a table can show them inline."""
    try:
        return unwrap("", envelope)
    except KeywordError as ex:
        return {"ok": False, "error": ex.error}
    except LibbyError as ex:
        return {"ok": False, "error": str(ex)}


def _rpc_show_one(lib: Libby, peer: str, name: str, timeout: float) -> Dict[str, Any]:
    return _peel(lib.rpc(peer, name, {}, ttl_ms=int(timeout * 1000)))


def cmd_show(namespace: argparse.Namespace) -> int:
    config = load_cli_config(namespace.config)
    group, daemon, keyword = parse_keyword(namespace.keyword, allow_pattern=True)
    peer = peer_id(group, daemon)
    timeout = namespace.timeout if namespace.timeout is not None else DEFAULT_TIMEOUT_S
    qualified_arg = f"{group}.{daemon}.{keyword}"

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        if "%" in keyword:
            matches = Client(lib).list(qualified_arg, timeout_s=timeout)
            if not matches:
                return 3
            # One show per match rather than a single keys.read: the CLI has to
            # keep working against daemons still running a libby without it,
            # and a human reading a handful of keywords gains nothing from the
            # round trip saved
            # The keyword is everything after <group>.<daemon>, so a dotted
            # one like the keygrabber's adc.lastsample keeps its prefix
            rows: List[Tuple[str, Dict[str, Any]]] = [
                (name, _rpc_show_one(lib, peer, parse_keyword(name)[2], timeout))
                for name in matches
            ]
            return _emit_many(rows, as_json=namespace.json)
        return _emit_one(
            qualified_arg,
            _rpc_show_one(lib, peer, keyword, timeout),
            as_json=namespace.json,
        )
    except LibbyError as ex:
        return _emit_error(qualified_arg, str(ex), as_json=namespace.json)
    except Exception as ex:
        logger.exception("show %s raised", qualified_arg)
        return _emit_error(qualified_arg, str(ex), as_json=namespace.json)
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def cmd_list(namespace: argparse.Namespace) -> int:
    config = load_cli_config(namespace.config)
    # Parse before opening a transport so a malformed pattern stays an argument error
    address = parse_address_pattern(namespace.pattern)
    # A pattern that spans daemons is answered by broadcast, which always runs
    # to its timeout, so it gets the shorter broadcast default
    one_daemon = address.keyword is not None and not address.spans_peers
    default_timeout = DEFAULT_TIMEOUT_S if one_daemon else DEFAULT_BROADCAST_TIMEOUT_S
    timeout = namespace.timeout if namespace.timeout is not None else default_timeout

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        client = Client(lib)
        if address.keyword is None:
            qualified_names = client.peers(namespace.pattern, timeout_s=timeout)
        else:
            qualified_names = client.list(namespace.pattern, timeout_s=timeout)
        if not qualified_names:
            if namespace.json:
                print(json.dumps([], indent=2))
            return 3
        return _emit_list(qualified_names, as_json=namespace.json)
    except LibbyError as ex:
        return _emit_error(namespace.pattern, str(ex), as_json=namespace.json)
    except Exception as ex:
        logger.exception("list %s raised", namespace.pattern)
        return _emit_error(namespace.pattern, str(ex), as_json=namespace.json)
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def cmd_describe(namespace: argparse.Namespace) -> int:
    config = load_cli_config(namespace.config)
    group, daemon, keyword = parse_keyword(namespace.keyword, allow_pattern=False)
    qualified = f"{group}.{daemon}.{keyword}"
    timeout = namespace.timeout if namespace.timeout is not None else DEFAULT_TIMEOUT_S

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        resp = Client(lib).describe(qualified, timeout_s=timeout)
        return _emit_describe(qualified, resp, as_json=namespace.json)
    except LibbyError as ex:
        return _emit_error(qualified, str(ex), as_json=namespace.json)
    except Exception as ex:
        logger.exception("describe %s raised", qualified)
        return _emit_error(qualified, str(ex), as_json=namespace.json)
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def cmd_modify(namespace: argparse.Namespace) -> int:
    config = load_cli_config(namespace.config)

    # Two forms accepted:
    #   modify <group>.<daemon>.<keyword>=<value>
    #   modify <group>.<daemon>.<keyword> <value>
    if namespace.value is None:
        if "=" not in namespace.keyword:
            return _emit_error(
                None,
                "modify: provide <keyword>=<value> or <keyword> <value>",
                as_json=namespace.json,
            )
        keyword_str, value_str = namespace.keyword.split("=", 1)
    else:
        keyword_str = namespace.keyword
        value_str = namespace.value

    group, daemon, keyword = parse_keyword(keyword_str)
    peer = peer_id(group, daemon)
    qualified = f"{group}.{daemon}.{keyword}"
    try:
        value = coerce_value(value_str)
    except ValueError as ex:
        return _emit_error(qualified, str(ex), as_json=namespace.json)

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        timeout = _modify_timeout(Client(lib), qualified, namespace.timeout)
        resp = _peel(lib.rpc(peer, keyword, {"value": value}, ttl_ms=int(timeout * 1000)))
        return _emit_one(qualified, resp, as_json=namespace.json)
    except Exception as ex:
        logger.exception("modify %s raised", qualified)
        return _emit_error(qualified, str(ex), as_json=namespace.json)
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def cmd_waitfor(namespace: argparse.Namespace) -> int:
    """Block until a keyword comparison holds, or the timeout expires."""
    config = load_cli_config(namespace.config)

    # Parse before connecting: a typo shouldn't need a reachable broker.
    try:
        parse_comparison(namespace.expression, daemon=namespace.daemon)
    except LibbyError as ex:
        return _emit_error(None, str(ex), as_json=namespace.json)

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        result = Client(lib).wait_for_result(
            namespace.expression,
            namespace.timeout,
            daemon=namespace.daemon,
            case=namespace.case,
            poll_s=namespace.poll,
        )
        logger.info(
            "waitfor %s satisfied=%s elapsed_s=%.1f polls=%d",
            namespace.expression, result.satisfied, result.elapsed_s, result.polls,
        )
        return _emit_wait(namespace.expression, result, as_json=namespace.json)
    except KeyboardInterrupt:
        return 130
    except Exception as ex:
        logger.exception("waitfor %s raised", namespace.expression)
        return _emit_error(namespace.expression, str(ex), as_json=namespace.json)
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def _parse_json(text: Optional[str]) -> Dict[str, Any]:
    if not text:
        return {}
    try:
        return json.loads(text)
    except Exception as ex:
        raise SystemExit(f"--data must be JSON: {ex}")


def cmd_req(namespace: argparse.Namespace) -> int:
    """Raw RPC for debugging — works on either transport."""
    config = load_cli_config(namespace.config)
    payload = _parse_json(namespace.data)
    timeout = namespace.timeout if namespace.timeout is not None else DEFAULT_TIMEOUT_S

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)
        ttl_ms = int(namespace.ttl_ms) if namespace.ttl_ms is not None else int(timeout * 1000)
        result = lib.rpc(namespace.peer, namespace.key, payload, ttl_ms=ttl_ms)
        print(json.dumps(result, indent=2))
        if isinstance(result, dict) and result.get("status") == "delivered":
            return 0
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as ex:
        logger.exception("req peer=%s key=%s raised", namespace.peer, namespace.key)
        print(f"libby req: {ex}", file=sys.stderr)
        return 2
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass


def cmd_sub(namespace: argparse.Namespace) -> int:
    """Subscribe to topics. ZMQ-only."""
    config = load_cli_config(namespace.config)
    if resolve_transport(namespace.transport, config) != "zmq":
        print("libby sub: only ZMQ transport is supported", file=sys.stderr)
        return 2
    if not namespace.topics:
        print("libby sub: provide at least one topic", file=sys.stderr)
        return 2

    stop_flag = False

    def on_signal(_s, _f):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    lib: Optional[Libby] = None
    try:
        lib = _mk_libby(namespace, config)

        def _printer(msg):
            try:
                print(json.dumps({
                    "source":  msg.env.sourceid,
                    "topic":   msg.env.key,
                    "payload": msg.env.payload,
                }, indent=2))
            except Exception as ex:
                print(f"[event decode error] {ex}", file=sys.stderr)

        for topic in namespace.topics:
            lib.listen(topic, _printer)
        lib.subscribe(*namespace.topics)

        print(f"[libby sub] up: id={namespace.self_id or DEFAULT_SELF_ID} topics={namespace.topics}")
        while not stop_flag:
            time.sleep(0.25)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as ex:
        logger.exception("sub topics=%s raised", namespace.topics)
        print(f"libby sub: {ex}", file=sys.stderr)
        return 2
    finally:
        if lib is not None:
            try:
                lib.stop()
            except Exception:
                pass
        print("[libby sub] stopped")


def _connection_key(namespace: argparse.Namespace, config: Dict[str, Any]) -> str:
    """Name the broker or address book a completion cache entry belongs to."""
    transport = resolve_transport(namespace.transport, config)
    if transport == "rabbitmq":
        return f"rabbitmq {_redact_url(resolve_rabbitmq_url(namespace.rabbitmq_url, config))}"
    if transport == "cyclonedds":
        return (f"cyclonedds {resolve_dds_domain(namespace.dds_domain, config)} "
                f"{resolve_dds_config(namespace.dds_config, config)}")
    return f"zmq {sorted(resolve_address_book(config, namespace.addr).items())}"


def _fetch_listings(namespace: argparse.Namespace) -> Listings:
    config = load_cli_config(namespace.config)

    def fetch(timeout_s: float) -> Listings:
        lib = _mk_libby(namespace, config)
        try:
            return Client(lib).peer_listings(timeout_s=timeout_s)
        finally:
            lib.stop()

    return cached_listings(_connection_key(namespace, config), fetch, CompletionCache())


# argcomplete also passes ``action`` and ``parser``, hence the catch-all
def _complete_address(prefix: str, parsed_args: argparse.Namespace, **_: Any) -> List[str]:
    """Complete a partial <group>.<daemon>.<keyword> argument."""
    try:
        return address_candidates(prefix, _fetch_listings(parsed_args))
    except Exception:  # pylint: disable=broad-exception-caught
        # A completer must never break the shell; an unreachable broker completes nothing
        return []


def _complete_peer(prefix: str, parsed_args: argparse.Namespace, **_: Any) -> List[str]:
    """Complete a partial <group>.<daemon> argument."""
    try:
        return peer_candidates(prefix, _fetch_listings(parsed_args))
    except Exception:  # pylint: disable=broad-exception-caught
        return []


def _complete_list(prefix: str, parsed_args: argparse.Namespace, **_: Any) -> List[str]:
    """Complete a partial list pattern, which may name daemons or keywords."""
    try:
        return list_candidates(prefix, _fetch_listings(parsed_args))
    except Exception:  # pylint: disable=broad-exception-caught
        return []


def _completed_by(
    action: argparse.Action,
    completer: Callable[..., List[str]] = _complete_address,
) -> argparse.Action:
    """Attach a completer to an argument; argcomplete finds it by attribute."""
    setattr(action, "completer", completer)
    return action


def cmd_completion(namespace: argparse.Namespace) -> int:
    """Print the shell code that wires TAB completion to the libby executable."""
    print(shellcode(["libby"], shell=namespace.shell))
    return 0


def _add_completion_verb(sub: argparse._SubParsersAction) -> None:
    """Register the completion verb, the one verb with no connection flags."""
    parser = sub.add_parser(
        "completion",
        help="Print shell code that enables TAB completion; eval it from your shell rc",
    )
    parser.add_argument("shell", choices=("bash", "zsh"))
    # main() reads the common logging flags, which this verb has no use for
    parser.set_defaults(func=cmd_completion, config=None, log_level=None,
                        log_file=None, verbose=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="libby",
        description="Libby CLI: show/modify keywords on libby peers.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("--config",
                       help=f"Path to cli_config.yaml (default: {DEFAULT_CONFIG_PATH})")
        p.add_argument("--transport", choices=TRANSPORTS,
                       help="Override transport (default: from config or 'rabbitmq')")
        p.add_argument("--rabbitmq-url",
                       help=f"Override RabbitMQ URL (default: ${RABBITMQ_URL_ENV}, then config, then '{DEFAULT_RABBITMQ_URL}')")
        p.add_argument("--dds-domain", type=int,
                       help=f"Override Cyclone DDS domain id (default: from config or {DEFAULT_DDS_DOMAIN})")
        p.add_argument("--dds-config",
                       help="Override Cyclone XML config, inline or a path/URI "
                            "(default: from config, else CYCLONEDDS_URI)")
        p.add_argument("--bind",
                       help=f"ZMQ ROUTER bind (default: {DEFAULT_BIND})")
        p.add_argument("--addr", action="append", metavar="peer=tcp://host:port",
                       help="ZMQ address-book entry; repeatable")
        p.add_argument("--self-id",
                       help=f"Local peer id (default: {DEFAULT_SELF_ID})")
        p.add_argument("--timeout", type=float,
                       help=f"Timeout seconds (default: {DEFAULT_TIMEOUT_S}, "
                            f"or the keyword's timeout_s metadata for modify)")
        p.add_argument("--json", action="store_true",
                       help="Emit JSON to stdout instead of the pretty text format")
        p.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
                       help=f"Triage log level (default: {DEFAULT_LOG_LEVEL}, "
                            "or the config's logging.level)")
        p.add_argument("--log-file",
                       help=f"Triage log file (default: {DEFAULT_LOG_FILE}, "
                            "or the config's logging.file)")
        p.add_argument("-v", "--verbose", action="store_true",
                       help="Also echo the triage log to stderr")

    # argparse %-formats help strings, so a literal % has to be escaped
    p_show = sub.add_parser("show", help="Read a keyword's value (%% allowed in keyword)")
    add_common(p_show)
    _completed_by(p_show.add_argument(
        "keyword", help="<group>.<daemon>.<keyword> (%% allowed in keyword segment)"))
    p_show.set_defaults(func=cmd_show)

    p_list = sub.add_parser("list", help="List keyword names, or daemons, matching a pattern")
    add_common(p_list)
    _completed_by(p_list.add_argument(
        "pattern",
        help="<group>.<daemon>[.<keyword-pattern>] (%% wildcard in any segment; "
             "without a keyword segment, list the matching daemons)",
    ), _complete_list)
    p_list.set_defaults(func=cmd_list)

    p_describe = sub.add_parser("describe", help="Show metadata for a keyword")
    add_common(p_describe)
    _completed_by(p_describe.add_argument(
        "keyword", help="<group>.<daemon>.<keyword> (exact, no wildcards)"))
    p_describe.set_defaults(func=cmd_describe)

    p_modify = sub.add_parser("modify", help="Set a keyword's value")
    add_common(p_modify)
    _completed_by(p_modify.add_argument(
        "keyword",
        help="<group>.<daemon>.<keyword>=<value> or <group>.<daemon>.<keyword> (+ value arg)",
    ))
    p_modify.add_argument("value", nargs="?",
                          help="Value (if not using = form)")
    p_modify.set_defaults(func=cmd_modify)

    p_waitfor = sub.add_parser(
        "waitfor",
        help="Block until a keyword comparison is true",
        description=(
            "Poll a keyword until a comparison holds. For this verb --timeout "
            "is the total time to wait (default: wait indefinitely), not the "
            "per-request RPC timeout. Exits 4 if the timeout expires with the "
            "comparison still false."
        ),
    )
    add_common(p_waitfor)
    p_waitfor.add_argument(
        "expression",
        help="'$<group>.<daemon>.<keyword> <op> <value>'; "
             "op is ==, !=, <, <=, >, >=",
    )
    _completed_by(p_waitfor.add_argument(
        "-d", "--daemon", metavar="<group>.<daemon>",
        help="Default daemon, so the expression can name a "
             "keyword bare (e.g. '$ismoving == false')"), _complete_peer)
    p_waitfor.add_argument("--case", action="store_true",
                           help="Compare strings case-sensitively "
                                "(default: case-insensitive)")
    p_waitfor.add_argument("--poll", type=float, default=DEFAULT_POLL_S,
                           help=f"Seconds between reads (default: {DEFAULT_POLL_S})")
    p_waitfor.set_defaults(func=cmd_waitfor)

    p_req = sub.add_parser("req", help="Raw RPC: send a keyed request and print the response")
    add_common(p_req)
    p_req.add_argument("-p", "--peer", required=True, help="Destination peer id")
    p_req.add_argument("-k", "--key", required=True, help="Key to request (service name)")
    p_req.add_argument("-d", "--data", help="JSON payload to send (default: {})")
    p_req.add_argument("--ttl-ms", type=int, help="Override TTL ms (default: timeout*1000)")
    p_req.set_defaults(func=cmd_req)

    p_sub = sub.add_parser("sub", help="Subscribe to topic(s) and print publishes (ZMQ only)")
    add_common(p_sub)
    p_sub.add_argument("topics", nargs="+", help="Topic(s) to subscribe to")
    p_sub.set_defaults(func=cmd_sub)

    _add_completion_verb(sub)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    # Without this every TAB also lists --flags, burying the addresses
    argcomplete.autocomplete(parser, always_complete_options=False)
    namespace = parser.parse_args(argv)

    try:
        cli_config = load_cli_config(namespace.config)
    except LibbyError as ex:
        # Core raises LibbyError; the CLI is the boundary that exits
        print(f"libby: {ex}", file=sys.stderr)
        return 2

    _setup_logging(namespace, cli_config)

    argv_display = shlex.join(_redact_argv(argv if argv is not None else sys.argv[1:]))
    logger.info("invoke cmd=%s argv=%s", namespace.cmd, argv_display)

    telemetry.configure(CLI_SERVICE_NAME, export_timeout_s=CLI_EXPORT_TIMEOUT_S,
                        export_metrics=False)
    try:
        return _run_command(namespace)
    finally:
        telemetry.flush()


def _run_command(namespace: argparse.Namespace) -> int:
    start = time.monotonic()
    try:
        with telemetry.operation(f"libby {namespace.cmd}"):
            rc = namespace.func(namespace)
    except LibbyError as ex:
        # Core raises LibbyError; the CLI is the boundary that exits
        logger.warning("cmd=%s failed: %s", namespace.cmd, ex)
        print(f"libby: {ex}", file=sys.stderr)
        rc = 2
    except SystemExit as ex:
        # Hard validation failures (bad keyword syntax, unreadable config)
        logger.warning("cmd=%s aborted: %s", namespace.cmd, ex.code)
        raise
    except Exception:
        logger.exception("cmd=%s crashed", namespace.cmd)
        raise
    elapsed_ms = (time.monotonic() - start) * 1000
    logger.info("cmd=%s exit=%s elapsed_ms=%.1f", namespace.cmd, rc, elapsed_ms)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

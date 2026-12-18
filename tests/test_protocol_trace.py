"""Record protocol traces, per transport, for TLA+ trace validation.

A daemon and a client exchange a show, a modify and a call to an unknown
keyword, with bamboo's Protocol.observer recording each event. With
LIBBY_TRACE_DIR set, each transport's events are also written there as
``<transport>.ndjson``, which tla/trace2tla.py turns into a model for
tla/ProtocolTrace.tla. The RabbitMQ and Cyclone DDS cases skip as in
test_client_integration.
"""
from __future__ import annotations

import json
import os
import threading
import unittest
from typing import Tuple

from libby import Client, LibbyError
from libby.daemon import LibbyDaemon
from tests.test_client_integration import (
    DDS_AVAILABLE, DDS_DOMAIN_ID, RABBITMQ_URL, _broker_available, _free_endpoint)

# The observer hangs off each side's bamboo Protocol
# pylint: disable=protected-access

GROUP_ID = "trace"


class _Fixture(LibbyDaemon):
    group_id = GROUP_ID
    discovery_enabled = False

    def on_start(self) -> None:
        state = {"pos": 10.0}
        self.keyword_registry.float("positionvalue", getter=lambda: state["pos"],
                                    setter=lambda v: state.update(pos=v), units="mm")


class _ZmqFixture(_Fixture):
    peer_id = "tracezmq"
    transport = "zmq"


class _RabbitFixture(_Fixture):
    peer_id = "tracerabbitmq"
    transport = "rabbitmq"
    rabbitmq_url = RABBITMQ_URL


class _DdsFixture(_Fixture):
    peer_id = "tracedds"
    transport = "cyclonedds"
    dds_domain_id = DDS_DOMAIN_ID


class _Bases:  # pylint: disable=too-few-public-methods
    """Namespace so unittest does not collect the base case itself."""

    class TraceCases(unittest.TestCase):
        """Each call's recorded result matches what the client saw."""

        transport = ""

        def start(self) -> Tuple[LibbyDaemon, Client]:
            """Return a started daemon and a client that can reach it."""
            raise NotImplementedError

        def setUp(self) -> None:
            self.events: list[dict] = []
            lock = threading.Lock()

            def record(event: dict) -> None:
                with lock:
                    self.events.append(event)

            self.daemon, self.client = self.start()
            self.peer = f"{GROUP_ID}.{self.daemon.peer_id}"
            self.daemon.libby.proto.observer = record
            self.client._libby.proto.observer = record

        def tearDown(self) -> None:
            self.client.close()
            self.daemon.stop()
            out = os.environ.get("LIBBY_TRACE_DIR")
            if out:
                with open(os.path.join(out, f"{self.transport}.ndjson"), "w", encoding="utf-8") as f:
                    f.writelines(json.dumps(e) + "\n" for e in self.events)

        def test_show_modify_and_timeout(self):
            """Two answered calls, then one the daemon drops for lack of a handler."""
            self.assertEqual(self.client.show(f"{self.peer}.positionvalue", timeout_s=2.0)["value"], 10.0)
            self.client.set(f"{self.peer}.positionvalue", 42.0, timeout_s=2.0)
            with self.assertRaises(LibbyError):
                self.client.show(f"{self.peer}.nosuchkeyword", timeout_s=0.3)

            results = [e["status"] for e in self.events
                       if e["event"] == "result" and e["dst"] == self.peer]
            self.assertEqual(results, ["answered", "answered", "timeout"])


class ZmqTraceTests(_Bases.TraceCases):
    transport = "zmq"

    def start(self):
        daemon = _ZmqFixture()
        daemon.bind = _free_endpoint()
        daemon.start()
        client = Client.zmq(bind=_free_endpoint(),
                            address_book={f"{GROUP_ID}.tracezmq": daemon.bind})
        return daemon, client


@unittest.skipUnless(_broker_available(), "no RabbitMQ broker reachable at amqp://localhost")
class RabbitMQTraceTests(_Bases.TraceCases):
    transport = "rabbitmq"

    def start(self):
        daemon = _RabbitFixture()
        daemon.start()
        return daemon, Client.rabbitmq(rabbitmq_url=RABBITMQ_URL)


@unittest.skipUnless(DDS_AVAILABLE, "cyclonedds not installed")
class CycloneDdsTraceTests(_Bases.TraceCases):
    transport = "cyclonedds"

    def start(self):
        daemon = _DdsFixture()
        daemon.start()
        return daemon, Client.cyclonedds(domain_id=DDS_DOMAIN_ID)


if __name__ == "__main__":
    unittest.main()

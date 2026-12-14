----------------------------- MODULE Transport -----------------------------
(* What the transport specs share: daemon processes addressed by wire id   *)
(* (two may share one), a fixed set of requests, and the properties.       *)
(* A process answers every REQ it receives with one RESP to the            *)
(* requester's wire id, as bamboo does.                                     *)
EXTENDS Naturals, FiniteSets, Bags

CONSTANTS
    Procs,
    Id,       \* Procs -> wire ids ("<group>.<peer>")
    Reqs,
    ReqFrom,  \* Reqs -> Procs
    ReqTo,    \* Reqs -> wire ids
    MaxDup

VARIABLES
    sent,  \* messages handed to the transport
    recv,  \* bag of <<message, receiving process>>
    lost   \* copies the transport dropped

Req(r)  == [kind |-> "REQ",  rid |-> r, src |-> Id[ReqFrom[r]], dst |-> ReqTo[r]]
Resp(r) == [kind |-> "RESP", rid |-> r, src |-> ReqTo[r],       dst |-> Id[ReqFrom[r]]]

Answer(m) == IF m.kind = "REQ" THEN {Resp(m.rid)} ELSE {}

Received == BagToSet(recv)

\* Copies beyond one per sent message, for the refinement mapping to Channel
Extra(pending) == BagCardinality(pending) + BagCardinality(recv) + lost - Cardinality(sent)

-----------------------------------------------------------------------------

\* A message reaches only processes holding its destination wire id
DeliveredToAddressee == \A e \in Received : Id[e[2]] = e[1].dst

\* A message is only received if it was sent
NoForgery == \A e \in Received : e[1] \in sent

\* A request is handled by one process at most
AtMostOneReceiver ==
    \A r \in Reqs : Cardinality({e \in Received : e[1] = Req(r)}) <= 1

\* A reply reaches only the process that made the request
ReplyReachesRequester ==
    \A e \in Received : e[1].kind = "RESP" => e[2] = ReqFrom[e[1].rid]
=============================================================================

---------------------------- MODULE ProtocolTrace ----------------------------
(* Trace validation: replay events that bamboo's Protocol.observer recorded *)
(* against Protocol. Each step takes the next event together with the      *)
(* Protocol action it records. Real delivery takes time, so time passes    *)
(* freely between events, and a message Protocol puts on the channel      *)
(* counts as sent only at its send event. A REQ the callee drops (no       *)
(* handler for its key) is a lost message. TLC finds TraceIncomplete       *)
(* violated iff a behaviour of Protocol accepts the whole trace.           *)
EXTENDS Naturals, Sequences, FiniteSets, Bags

CONSTANT Trace  \* Seq of [event, peer, type, rid, src, dst, status], from trace2tla.py

VARIABLES clock, net, dups, st, ackGot, respFrom, deadline, result, rx, hEnd, i,
          unsent  \* messages on the channel whose send event is still to come

pvars == <<clock, net, dups, st, ackGot, respFrom, deadline, result, rx, hEnd>>

Rids  == {Trace[k].rid : k \in DOMAIN Trace}
Wires == {Trace[k].src : k \in DOMAIN Trace} \cup {Trace[k].dst : k \in DOMAIN Trace}

\* The REQ event that first names r
ReqOf(r) == Trace[CHOOSE k \in DOMAIN Trace :
                      /\ Trace[k].rid = r /\ Trace[k].type = "REQ"
                      /\ \A j \in 1..k-1 : Trace[j].rid # r]

\* Enough for each call's wait to expire
MaxTime == 2 + Cardinality(Rids)

P == INSTANCE Protocol WITH
        Peers <- Wires, Reqs <- Rids, NoPeer <- "", NoReq <- "",
        Caller <- [r \in Rids |-> ReqOf(r).src],
        Callee <- [r \in Rids |-> ReqOf(r).dst],
        Parent <- [r \in Rids |-> ""],
        HandlerTime <- [r \in Rids |-> 0],
        Timeout <- 2, MaxTime <- MaxTime,
        LossAllowed <- TRUE, MaxDup <- 0

Msg(e) == P!Msg(e.type, e.rid, e.src, e.dst)

Sent(e) ==
    /\ Msg(e) \in unsent
    /\ unsent' = unsent \ {Msg(e)}
    /\ UNCHANGED pvars

\* The handler runs after the ACK is sent
Running(e) ==
    /\ rx[e.peer] = e.rid
    /\ P!Msg("ACK", e.rid, e.peer, e.src) \notin unsent
    /\ UNCHANGED <<pvars, unsent>>

Received(e) ==
    /\ e.peer = e.dst
    /\ BagIn(Msg(e), net) /\ Msg(e) \notin unsent
    /\ \/ P!Receive(Msg(e))
       \/ e.type = "REQ" /\ P!Fault /\ net' = net (-) SetToBag({Msg(e)})
    /\ unsent' = unsent \cup {m \in BagToSet(net') : ~BagIn(m, net)}

CallerStep(e, s) == P!CallerStep(e.rid) /\ st'[e.rid] = s /\ UNCHANGED unsent

\* Root REQs are on the channel from Init, ACKs from RecvReq
Replay(e) ==
    CASE e.event = "send" /\ e.type = "RESP"     -> P!HandlerReturn(e.peer) /\ rx[e.peer] = e.rid /\ UNCHANGED unsent
      [] e.event = "send"                        -> Sent(e)
      [] e.event = "recv"                        -> Received(e)
      [] e.event \in {"handler_start", "handler_end"} -> Running(e)
      [] e.event = "acked"                       -> CallerStep(e, "waitResp")
      [] e.event = "result"                      -> CallerStep(e, "done") /\ result'[e.rid] = e.status
      [] OTHER                                   -> FALSE

Init == P!Init /\ i = 0 /\ unsent = BagToSet(net)

Next ==
    \/ i < Len(Trace) /\ Replay(Trace[i + 1]) /\ i' = i + 1
    \/ /\ clock < MaxTime
       /\ clock' = clock + 1
       /\ UNCHANGED <<net, dups, st, ackGot, respFrom, deadline, result, rx, hEnd, i, unsent>>

Spec == Init /\ [][Next]_<<pvars, i, unsent>>

TraceIncomplete == i < Len(Trace)
=============================================================================

------------------------------ MODULE Protocol -----------------------------
(* bamboo's direct request/reply (protocol/protocol.py) over Channel.       *)
(*                                                                          *)
(* A caller waits Timeout for the ACK, then RespWindow for the RESP. Each   *)
(* peer handles frames on one rx thread, which also runs request handlers,  *)
(* so a peer receives nothing while a handler runs. Time advances in ticks; *)
(* frame delivery and protocol steps take no time, handlers take            *)
(* HandlerTime ticks.                                                       *)
EXTENDS Naturals, Bags

CONSTANTS
    Peers, Reqs,
    NoPeer, NoReq,
    Caller,       \* Reqs -> Peers
    Callee,       \* Reqs -> Peers
    Parent,       \* Reqs -> Reqs \cup {NoReq}: the handler that makes this call
    HandlerTime,  \* Reqs -> Nat
    Timeout, MaxTime,
    LossAllowed, MaxDup

ASSUME \A r \in Reqs : Parent[r] # NoReq => Caller[r] = Callee[Parent[r]]

RespWindow == Timeout \div 2

VARIABLES
    clock,
    net, dups,
    st,        \* caller side: "idle", "waitAck", "waitResp" or "done"
    ackGot,    \* the ACK reached the caller's wait queue
    respFrom,  \* sender of the first RESP queued for the caller, or NoPeer
    deadline,  \* when the current wait of the caller expires
    result,    \* "none", "answered", "no_answer" or "timeout"
    rx,        \* Peers -> the request whose handler holds the rx thread, or NoReq
    hEnd       \* Reqs -> earliest tick the handler can return

vars == <<clock, net, dups, st, ackGot, respFrom, deadline, result, rx, hEnd>>

Chan == INSTANCE Channel

Msg(t, r, s, d) == [type |-> t, rid |-> r, src |-> s, dst |-> d]

Children(r) == {c \in Reqs : Parent[c] = r}

Waiting(r) == st[r] \in {"waitAck", "waitResp"}

Init ==
    /\ clock = 0
    /\ net = SetToBag({Msg("REQ", r, Caller[r], Callee[r]) : r \in {q \in Reqs : Parent[q] = NoReq}})
    /\ dups = 0
    /\ st = [r \in Reqs |-> IF Parent[r] = NoReq THEN "waitAck" ELSE "idle"]
    /\ ackGot = [r \in Reqs |-> FALSE]
    /\ respFrom = [r \in Reqs |-> NoPeer]
    /\ deadline = [r \in Reqs |-> IF Parent[r] = NoReq THEN Timeout ELSE 0]
    /\ result = [r \in Reqs |-> "none"]
    /\ rx = [p \in Peers |-> NoReq]
    /\ hEnd = [r \in Reqs |-> 0]

-----------------------------------------------------------------------------
(* rx thread *)

\* ACK at once, then run the handler, which first makes its nested calls
RecvReq(m) ==
    LET p     == m.dst
        calls == {c \in Children(m.rid) : st[c] = "idle"}
    IN  /\ rx' = [rx EXCEPT ![p] = m.rid]
        /\ hEnd' = [hEnd EXCEPT ![m.rid] = clock + HandlerTime[m.rid]]
        /\ Chan!Exchange(m, {Msg("ACK", m.rid, p, m.src)}
                            \cup {Msg("REQ", c, p, Callee[c]) : c \in calls})
        /\ st' = [r \in Reqs |-> IF r \in calls THEN "waitAck" ELSE st[r]]
        /\ deadline' = [r \in Reqs |-> IF r \in calls THEN clock + Timeout ELSE deadline[r]]
        /\ UNCHANGED <<ackGot, respFrom, result>>

\* A late ACK or RESP finds no wait queue and is dropped
RecvAck(m) ==
    /\ ackGot' = IF Waiting(m.rid) THEN [ackGot EXCEPT ![m.rid] = TRUE] ELSE ackGot
    /\ Chan!Exchange(m, {})
    /\ UNCHANGED <<st, respFrom, deadline, result, rx, hEnd>>

RecvResp(m) ==
    /\ respFrom' = IF Waiting(m.rid) /\ respFrom[m.rid] = NoPeer
                   THEN [respFrom EXCEPT ![m.rid] = m.src] ELSE respFrom
    /\ Chan!Exchange(m, {})
    /\ UNCHANGED <<st, ackGot, deadline, result, rx, hEnd>>

Receive(m) ==
    /\ rx[m.dst] = NoReq
    /\ CASE m.type = "REQ"  -> RecvReq(m)
         [] m.type = "ACK"  -> RecvAck(m)
         [] m.type = "RESP" -> RecvResp(m)
    /\ UNCHANGED clock

HandlerReturn(p) ==
    LET r == rx[p]
    IN  /\ r # NoReq
        /\ clock >= hEnd[r]
        /\ \A c \in Children(r) : st[c] = "done"
        /\ rx' = [rx EXCEPT ![p] = NoReq]
        /\ Chan!Send({Msg("RESP", r, p, Caller[r])})
        /\ UNCHANGED <<clock, st, ackGot, respFrom, deadline, result, hEnd>>

-----------------------------------------------------------------------------
(* Caller thread, blocked in Protocol._request_with_timeout *)

Finish(r, res) ==
    /\ st' = [st EXCEPT ![r] = "done"]
    /\ result' = [result EXCEPT ![r] = res]

GotAck(r) ==
    /\ st[r] = "waitAck" /\ ackGot[r]
    /\ st' = [st EXCEPT ![r] = "waitResp"]
    /\ deadline' = [deadline EXCEPT ![r] = clock + RespWindow]
    /\ UNCHANGED <<result>>

AckTimeout(r) ==
    /\ st[r] = "waitAck" /\ ~ackGot[r] /\ clock >= deadline[r]
    /\ Finish(r, "timeout")
    /\ UNCHANGED deadline

GotResp(r) ==
    /\ st[r] = "waitResp" /\ respFrom[r] # NoPeer
    /\ Finish(r, "answered")
    /\ UNCHANGED deadline

\* bamboo reports "delivered" with resp None
RespTimeout(r) ==
    /\ st[r] = "waitResp" /\ respFrom[r] = NoPeer /\ clock >= deadline[r]
    /\ Finish(r, "no_answer")
    /\ UNCHANGED deadline

CallerStep(r) ==
    /\ GotAck(r) \/ AckTimeout(r) \/ GotResp(r) \/ RespTimeout(r)
    /\ UNCHANGED <<clock, net, dups, ackGot, respFrom, rx, hEnd>>

-----------------------------------------------------------------------------

Urgent ==
    \/ \E m \in Chan!InFlight : Receive(m)
    \/ \E p \in Peers : HandlerReturn(p)
    \/ \E r \in Reqs : CallerStep(r)

\* Time passes only once nothing can happen at the current tick
Tick ==
    /\ clock < MaxTime
    /\ ~ENABLED Urgent
    /\ clock' = clock + 1
    /\ UNCHANGED <<net, dups, st, ackGot, respFrom, deadline, result, rx, hEnd>>

Fault ==
    /\ Chan!Fault
    /\ UNCHANGED <<clock, st, ackGot, respFrom, deadline, result, rx, hEnd>>

\* A run ends once every call has returned; TLC reports a deadlock if MaxTime comes first
Stop ==
    /\ \A r \in Reqs : ~Waiting(r)
    /\ UNCHANGED vars

Next == Urgent \/ Tick \/ Fault \/ Stop

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* Properties that hold over any channel *)

TypeOK ==
    /\ clock \in 0..MaxTime
    /\ Chan!TypeOK
    /\ st \in [Reqs -> {"idle", "waitAck", "waitResp", "done"}]
    /\ ackGot \in [Reqs -> BOOLEAN]
    /\ respFrom \in [Reqs -> Peers \cup {NoPeer}]
    /\ result \in [Reqs -> {"none", "answered", "no_answer", "timeout"}]
    /\ rx \in [Peers -> Reqs \cup {NoReq}]

\* A call returns by its deadline whatever the channel does
CallsReturn == \A r \in Reqs : Waiting(r) => clock <= deadline[r]

\* The answer a caller gets is the reply of the peer it called
AnswerFromCallee == \A r \in Reqs : result[r] = "answered" => respFrom[r] = Callee[r]

ResultFinal == [][\A r \in Reqs : result[r] # "none" => result'[r] = result[r]]_vars

(* Properties for a reliable channel and live peers *)

\* A call to a live peer that serves the key never times out
NoTimeout == \A r \in Reqs : result[r] # "timeout"

\* A call that the callee answers returns that answer
NoLostAnswer == \A r \in Reqs : result[r] # "no_answer"
=============================================================================

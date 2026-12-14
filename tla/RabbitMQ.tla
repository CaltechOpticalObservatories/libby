----------------------------- MODULE RabbitMQ ------------------------------
(* RabbitMQTransport: each process declares one exclusive queue named by   *)
(* its wire id and bound to it on libby.direct; publishes to an unbound    *)
(* routing key are dropped. A second process with the same wire id fails   *)
(* the exclusive declare, and its rx thread exits silently. A lost         *)
(* connection deletes the queue and its messages; the rx thread redeclares *)
(* it, retrying while another process holds the name.                      *)
EXTENDS Transport, Sequences

CONSTANTS NoProc, MaxReconnects

VARIABLES
    rx,      \* Procs -> "off", "up", "down" (reconnecting) or "dead"
    owner,   \* wire id -> the process holding its queue, or NoProc
    queue,   \* wire id -> Seq of messages
    reconnects

vars == <<sent, recv, lost, rx, owner, queue, reconnects>>

Ids == {Id[p] : p \in Procs} \cup {ReqTo[r] : r \in Reqs}

Init ==
    /\ sent = {} /\ recv = EmptyBag /\ lost = 0
    /\ rx = [p \in Procs |-> "off"]
    /\ owner = [i \in Ids |-> NoProc]
    /\ queue = [i \in Ids |-> <<>>]
    /\ reconnects = 0

\* Queues after publishing m to libby.direct
Publish(q, m) == IF owner[m.dst] # NoProc THEN [q EXCEPT ![m.dst] = Append(@, m)] ELSE q

Unrouted(ms) == Cardinality({m \in ms : owner[m.dst] = NoProc})

Start(p) ==
    /\ rx[p] = "off"
    /\ IF owner[Id[p]] = NoProc
       THEN rx' = [rx EXCEPT ![p] = "up"] /\ owner' = [owner EXCEPT ![Id[p]] = p]
       ELSE rx' = [rx EXCEPT ![p] = "dead"] /\ UNCHANGED owner
    /\ UNCHANGED <<sent, recv, lost, queue, reconnects>>

SendReq(r) ==
    /\ rx[ReqFrom[r]] # "off"
    /\ Req(r) \notin sent
    /\ sent' = sent \cup {Req(r)}
    /\ queue' = Publish(queue, Req(r))
    /\ lost' = lost + Unrouted({Req(r)})
    /\ UNCHANGED <<recv, rx, owner, reconnects>>

\* A REQ is answered in the same step; a RESP needs no answer
Consume(p) ==
    LET i  == Id[p]
        m  == Head(queue[i])
        q1 == [queue EXCEPT ![i] = Tail(@)]
    IN  /\ rx[p] = "up"
        /\ queue[i] # <<>>
        /\ recv' = recv (+) SetToBag({<<m, p>>})
        /\ sent' = sent \cup Answer(m)
        /\ queue' = IF m.kind = "REQ" THEN Publish(q1, Resp(m.rid)) ELSE q1
        /\ lost' = lost + Unrouted(Answer(m))
        /\ UNCHANGED <<rx, owner, reconnects>>

ConnectionLost(p) ==
    /\ rx[p] = "up"
    /\ reconnects < MaxReconnects
    /\ rx' = [rx EXCEPT ![p] = "down"]
    /\ owner' = [owner EXCEPT ![Id[p]] = NoProc]
    /\ lost' = lost + Len(queue[Id[p]])
    /\ queue' = [queue EXCEPT ![Id[p]] = <<>>]
    /\ reconnects' = reconnects + 1
    /\ UNCHANGED <<sent, recv>>

\* Retried until the name is free
Redeclare(p) ==
    /\ rx[p] = "down"
    /\ owner[Id[p]] = NoProc
    /\ rx' = [rx EXCEPT ![p] = "up"]
    /\ owner' = [owner EXCEPT ![Id[p]] = p]
    /\ UNCHANGED <<sent, recv, lost, queue, reconnects>>

Next ==
    \/ \E p \in Procs : Start(p) \/ Consume(p) \/ ConnectionLost(p) \/ Redeclare(p)
    \/ \E r \in Reqs : SendReq(r)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------

Pending == SetToBag(UNION {{queue[i][k] : k \in 1..Len(queue[i])} : i \in Ids})

Chan == INSTANCE Channel WITH net <- Pending, dups <- Extra(Pending), LossAllowed <- TRUE

ChannelSpec == Chan!Spec
=============================================================================

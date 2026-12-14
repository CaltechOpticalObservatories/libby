----------------------------- MODULE CycloneDds ----------------------------
(* CycloneDdsTransport: each process reads libby_direct in the partition   *)
(* named by its wire id, and writes a direct message into the partition    *)
(* of the destination id. A write reaches, reliably and in order, every    *)
(* reader in that partition its writer has matched by then, and is lost   *)
(* for the rest; discovery matches writers and readers in any order.       *)
EXTENDS Transport, Sequences

VARIABLES
    matched,  \* matched[s][q]: s's writer for Id[q]'s partition has matched q's reader
    rq        \* rq[s][q]: Seq of samples from s waiting in q's reader

vars == <<sent, recv, lost, matched, rq>>

Init ==
    /\ sent = {} /\ recv = EmptyBag /\ lost = 0
    /\ matched = [s \in Procs |-> [q \in Procs |-> FALSE]]
    /\ rq = [s \in Procs |-> [q \in Procs |-> <<>>]]

Match(s, q) ==
    /\ ~matched[s][q]
    /\ matched' = [matched EXCEPT ![s][q] = TRUE]
    /\ UNCHANGED <<sent, recv, lost, rq>>

Readers(s, m) == {q \in Procs : Id[q] = m.dst /\ matched[s][q]}

Write(s, m, r) ==
    /\ rq' = [x \in Procs |-> [q \in Procs |->
                IF x = s /\ q \in Readers(s, m) THEN Append(r[x][q], m) ELSE r[x][q]]]
    /\ lost' = lost + (IF Readers(s, m) = {} THEN 1 ELSE 0)

SendReq(r) ==
    /\ Req(r) \notin sent
    /\ sent' = sent \cup {Req(r)}
    /\ Write(ReqFrom[r], Req(r), rq)
    /\ UNCHANGED <<recv, matched>>

Take(q) ==
    \E s \in Procs :
        LET m  == Head(rq[s][q])
            r1 == [rq EXCEPT ![s][q] = Tail(@)]
        IN  /\ rq[s][q] # <<>>
            /\ recv' = recv (+) SetToBag({<<m, q>>})
            /\ sent' = sent \cup Answer(m)
            /\ IF m.kind = "REQ"
               THEN Write(q, Resp(m.rid), r1)
               ELSE rq' = r1 /\ UNCHANGED lost
            /\ UNCHANGED matched

Next ==
    \/ \E s, q \in Procs : Match(s, q)
    \/ \E r \in Reqs : SendReq(r)
    \/ \E q \in Procs : Take(q)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------

Held == UNION {{<<s, q, k>> : k \in 1..Len(rq[s][q])} : s, q \in Procs}

Pending == [m \in {rq[e[1]][e[2]][e[3]] : e \in Held} |->
               Cardinality({e \in Held : rq[e[1]][e[2]][e[3]] = m})]

Chan == INSTANCE Channel WITH net <- Pending, dups <- Extra(Pending), LossAllowed <- TRUE

ChannelSpec == Chan!Spec
=============================================================================

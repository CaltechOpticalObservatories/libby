-------------------------------- MODULE Zmq --------------------------------
(* ZmqTransport: each process binds a ROUTER and sends to a peer through a *)
(* DEALER, identified by its own wire id, connected to the endpoint the    *)
(* address book (Book) gives for the destination id. A ROUTER accepts each *)
(* identity from the first process that connects with it and drops what   *)
(* later connections with the same identity send. Replies take the same   *)
(* address book route, so they go to Book[requester id].                   *)
EXTENDS Transport, Sequences

CONSTANTS NoProc, Book  \* Book: wire id -> the process at its endpoint

VARIABLES
    link,   \* link[s][t]: Seq of messages from s's DEALER to t's ROUTER
    ident   \* ident[t][i]: the process whose connection holds identity i at t, or NoProc

vars == <<sent, recv, lost, link, ident>>

Ids == {Id[p] : p \in Procs} \cup {ReqTo[r] : r \in Reqs}

Init ==
    /\ sent = {} /\ recv = EmptyBag /\ lost = 0
    /\ link = [s \in Procs |-> [t \in Procs |-> <<>>]]
    /\ ident = [t \in Procs |-> [i \in Ids |-> NoProc]]

Accepted(s, t) == ident[t][Id[s]] \in {NoProc, s}

\* Send m from s; the first send connects the DEALER
SendFrom(s, m, l) ==
    LET t == Book[m.dst]
    IN  /\ ident' = IF ident[t][Id[s]] = NoProc
                    THEN [ident EXCEPT ![t][Id[s]] = s] ELSE ident
        /\ link' = IF Accepted(s, t) THEN [l EXCEPT ![s][t] = Append(@, m)] ELSE l
        /\ lost' = lost + (IF Accepted(s, t) THEN 0 ELSE 1)

SendReq(r) ==
    /\ Req(r) \notin sent
    /\ sent' = sent \cup {Req(r)}
    /\ SendFrom(ReqFrom[r], Req(r), link)
    /\ UNCHANGED recv

Receive(t) ==
    \E s \in Procs :
        LET m  == Head(link[s][t])
            l1 == [link EXCEPT ![s][t] = Tail(@)]
        IN  /\ link[s][t] # <<>>
            /\ recv' = recv (+) SetToBag({<<m, t>>})
            /\ sent' = sent \cup Answer(m)
            /\ IF m.kind = "REQ"
               THEN SendFrom(t, Resp(m.rid), l1)
               ELSE link' = l1 /\ UNCHANGED <<ident, lost>>

Next == (\E r \in Reqs : SendReq(r)) \/ (\E t \in Procs : Receive(t))

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------

Pending == SetToBag(UNION {{link[s][t][k] : k \in 1..Len(link[s][t])} : s, t \in Procs})

Chan == INSTANCE Channel WITH net <- Pending, dups <- Extra(Pending), LossAllowed <- TRUE

ChannelSpec == Chan!Spec
=============================================================================

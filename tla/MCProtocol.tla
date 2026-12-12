------------------------------ MODULE MCProtocol ------------------------------
(* Bounded scenarios for TLC; each .cfg picks one *)
EXTENDS Protocol, TLC

CONSTANTS a, b, c, r1, r2, r3

MCPeers == {a, b, c}

\* Three callers, two of them queued behind each other on b's rx thread
ConcurrentReqs == {r1, r2, r3}
ConcurrentCaller == (r1 :> a) @@ (r2 :> c) @@ (r3 :> b)
ConcurrentCallee == (r1 :> b) @@ (r2 :> b) @@ (r3 :> c)
ConcurrentParent == [r \in ConcurrentReqs |-> NoReq]
ConcurrentHandlerTime == [r \in ConcurrentReqs |-> 1]

\* As Concurrent; each handler fits the reply window, together they outlast that of b's own call r3
BusyHandlerTime == (r1 :> 2) @@ (r2 :> 2) @@ (r3 :> 1)

\* b's handler for r1 calls c (r2) while c calls b (r3)
NestedReqs == {r1, r2, r3}
NestedCaller == (r1 :> a) @@ (r2 :> b) @@ (r3 :> c)
NestedCallee == (r1 :> b) @@ (r2 :> c) @@ (r3 :> b)
NestedParent == (r1 :> NoReq) @@ (r2 :> r1) @@ (r3 :> NoReq)
NestedHandlerTime == [r \in NestedReqs |-> 1]

\* A handler slower than half the timeout
SlowReqs == {r1}
SlowCaller == r1 :> a
SlowCallee == r1 :> b
SlowParent == r1 :> NoReq
SlowHandlerTime == r1 :> 3
=============================================================================

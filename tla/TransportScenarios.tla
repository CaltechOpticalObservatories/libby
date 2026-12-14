-------------------------- MODULE TransportScenarios ------------------------
(* Bounded scenarios shared by the transport models: p1 and p2 call x, and *)
(* x calls A, which is p1 alone or p1 and p2 sharing a wire id             *)
EXTENDS TLC

CONSTANTS p1, p2, x, A, B, X, r1, r2, r3

ScenarioProcs == {p1, p2, x}
ScenarioReqs == {r1, r2, r3}
ScenarioReqFrom == (r1 :> p1) @@ (r2 :> p2) @@ (r3 :> x)
ScenarioReqTo == (r1 :> X) @@ (r2 :> X) @@ (r3 :> A)

UniqueId == (p1 :> A) @@ (p2 :> B) @@ (x :> X)
UniqueBook == (A :> p1) @@ (B :> p2) @@ (X :> x)

DupId == (p1 :> A) @@ (p2 :> A) @@ (x :> X)
\* Every peer's address book lists p1's endpoint for A
DupBook == (A :> p1) @@ (X :> x)
=============================================================================

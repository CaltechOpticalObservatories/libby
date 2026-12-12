------------------------------ MODULE Channel ------------------------------
(* The weakest delivery contract of libby's transports: messages may be   *)
(* reordered, lost (if LossAllowed) and duplicated (up to MaxDup times).   *)
EXTENDS Naturals, FiniteSets, Bags

CONSTANTS LossAllowed, MaxDup

VARIABLES net, dups

Init == net = EmptyBag /\ dups = 0

TypeOK == IsABag(net) /\ dups \in 0..MaxDup

InFlight == BagToSet(net)

\* Take m off the channel and put the messages in out on it, in one step
Exchange(m, out) ==
    /\ net' = (net (-) SetToBag({m})) (+) SetToBag(out)
    /\ UNCHANGED dups

Send(out) ==
    /\ net' = net (+) SetToBag(out)
    /\ UNCHANGED dups

Lose ==
    /\ LossAllowed
    /\ \E m \in InFlight : net' = net (-) SetToBag({m})
    /\ UNCHANGED dups

Duplicate ==
    /\ dups < MaxDup
    /\ \E m \in InFlight : net' = net (+) SetToBag({m})
    /\ dups' = dups + 1

Fault == Lose \/ Duplicate

\* The contract a transport refines: copies leave freely (delivered or lost),
\* and each copy beyond one per newly sent message counts against MaxDup
NewDups == BagCardinality(net' (-) net)
           - Cardinality({m \in BagToSet(net' (-) net) : ~BagIn(m, net)})

Contract == dups' = dups + NewDups /\ dups' <= MaxDup

Spec == Init /\ [][Contract]_<<net, dups>>
=============================================================================

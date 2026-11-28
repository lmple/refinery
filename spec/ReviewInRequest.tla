--------------------------- MODULE ReviewInRequest ---------------------------
(* Review.tla with the bug of run web-ui.1 planted: publishing runs inside  *)
(* the agent's request (PublishInRequest = TRUE), so the caller going away *)
(* cancels it. make tla must reach a gate left stranded: up, its record    *)
(* uncommitted, and no publish owed. A separate module only because make   *)
(* tla runs one .cfg per module.                                           *)
EXTENDS Review

\* Reachability witness (ReviewInRequest_reach.cfg): MUST be violated.
NeverGateStranded == PendingWhileUncommitted
=============================================================================

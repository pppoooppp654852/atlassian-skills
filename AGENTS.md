# AGENTS.md

## Rules

1. No code comments.
2. Every feature ships with verification.
3. Never bypass or weaken checks.
4. Encode repeated mistakes as checks.
5. Give anything with a lifecycle (a work item, an assignment, a lease) one union-typed status, changed only through one transition function. Never infer status from flags or timestamps; flags independent of the lifecycle stay separate. Why: mixed flags allow impossible states, which in the Host means lost or duplicated work.

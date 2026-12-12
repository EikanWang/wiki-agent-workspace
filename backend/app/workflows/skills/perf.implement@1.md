# Kernel performance: implement the reserved plan (revision 1)

You are given exactly one reserved plan (its reservation id, plan id and identity), the base commit it applies to
and the scoped source snapshot of that base.

- Read the source snapshot with `perf.read_artifact` if you need it.
- Write a unified diff that implements this plan's transformation at its locations with its parameters, and
  nothing else, on the given base.
- Submit it once with `perf.submit_patch` (`reservationId`, `planId`, `base`, `diff`). Answer `candidate` with the
  `reservationId`, `planId`, `planIdentity`, `base` and the `patch` reference the tool returned. A reply whose
  bindings do not match the reservation is refused before any build.
- You do not build, measure, open or merge PRs, or decide acceptance: the trusted job adapter builds and measures
  the patch in an isolated workspace, and the validation task records the gate decision.

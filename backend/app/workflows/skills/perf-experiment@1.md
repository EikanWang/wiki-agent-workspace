# Kernel performance experiment (revision 1)

Choose one primary hypothesis for this round from the ranked profile of the current baseline.

- Consider only the candidate signals you are given (rejected hypotheses for this baseline are already removed).
- A hypothesis is credible when its estimated recoverable time is at least the minimum improvement threshold of
  the current target baseline. If none is credible, answer `no_candidate` and list the remaining signals.
- Run the experiment with `perf.run_experiment`, then describe the candidate: workload, bottleneck, causal
  hypothesis, expected improvement, the experiment that tests it, the efficiency projection when you have one, and
  the candidate commit and branches the tool returned.
- Measurements and the acceptance gate belong to the runtime: you do not measure, merge or decide acceptance.

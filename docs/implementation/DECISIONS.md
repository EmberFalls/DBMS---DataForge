# Implementation decisions

1. MySQL is the only target database. DataForge plans schemas and imports data; it does
   not implement database-engine internals.
2. The CLI remains the product interface. The interactive file picker is retained.
3. Primary keys are table-level tuples so composite keys are representable.
4. Profiles describe observed uniqueness and dependencies as hypotheses, not domain
   facts. Users must declare/confirm rules used for decomposition.
5. 4NF/5NF are advanced opt-in modes. Reject rules that cannot be checked soundly;
   a successful join on one finite dataset is not a universal mathematical proof.
6. Imports fail on destination-table conflicts by default. Data is staged under unique
   names and final tables are published only after validation.
7. Phases 7–8 (query/report UI and final release/benchmark work) are outside the current
   authorized implementation scope.

# Draft: comment for apache/ossie-converters#44

Post this on https://github.com/apache/ossie-converters/issues/44 before opening a pull request.
It credits the issue author, shows working code, and asks the maintainers the questions
that decide the pull request's shape. Edit freely; it is written in your voice.

---

Hi @utkarshparekh, thank you for writing up such a clear proposal. I was looking for an
unclaimed converter to work on and this one is a great fit, since Superset is also an
Apache project.

I've built a working prototype that follows the v1 scope you outlined: static bundles only,
physical and virtual datasets, calculated columns, temporal flags, metrics, Jinja preserved
and reported rather than executed, and Superset-only properties kept in a versioned
`SUPERSET` extension. A few results so far:

- Ossie → Superset → Ossie is identical for the example models in `apache/ossie` (TPC-DS,
  flights, SAP Business Partner, and the portability fixtures I tested).
- Superset → Ossie → Superset restores a realistic export exactly, including Jinja datasets
  and inactive columns.
- Exported metrics compute the same numbers in DuckDB as the Ossie definitions, and every
  key written is one that Superset's `ImportV1` schemas accept.

On your design questions, I went with: relationships kept in a round-trip block and
reported as not representable; cross-dataset metrics reported by default, or placed on an
opt-in generated joined dataset when all their aggregates share one anchor; and metric
names that clash with a column renamed deterministically.

If you're still planning to work on this, I'd be very happy to collaborate or hand over
anything useful. If not, would the maintainers be open to a pull request adding
`superset/` with this scope? I'd also open a small companion pull request in
`apache/ossie` to register `SUPERSET` in `extensions/vendors.md`. Happy to adjust the
approach to whatever direction you prefer.

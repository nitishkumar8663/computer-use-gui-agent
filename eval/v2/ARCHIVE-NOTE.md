# eval/v2 archive note

Frozen v2: 2026-12-03T08:43:45Z, SHA-256
7b73edd253945585464bfaf2221957997b2f60c6a353d3b33e9adcf60c88701a.
Dev 70/70 GO, holdout 30/30 GO. Superseded by v3 (identical cases,
scorer and thresholds; v3 differs only by one prose character in
EVAL.md).

One archival change, made 3 Dec 2026 for the Unslop gate: the
archived EVAL.md had one em dash (hold-run-05 bullet). The gate
scans the whole tree including archives, so the em dash became
" - " in the archived EVAL.md. Cases, scorer and thresholds are
unchanged.

The original frozen bytes are preserved in EVAL.md.orig.gz and
recompute to the recorded hash:

  python3 -c "
  import gzip, hashlib
  d = hashlib.sha256()
  for name, data in [('eval_set.json', open('eval_set.json','rb').read()),
                     ('score.py', open('score.py','rb').read()),
                     ('EVAL.md', gzip.open('EVAL.md.orig.gz','rb').read())]:
      d.update(f'== {name} ==\n'.encode()); d.update(data); d.update(b'\n')
  print(d.hexdigest())"

Consequence: `evalkit verify` on this directory reports a
mismatch, by design. The FROZEN.md record was left untouched, so
the frozen hash above is the record as frozen.

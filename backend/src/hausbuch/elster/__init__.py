"""ELSTER filing through ERiC (phase-12.md §5, D688).

`runner` is the only code that loads ELSTER's C library; it runs as its own short-lived child
process, started by `process`. `fake` answers the same JSON contract for tests. `spike` holds
the hand-built synthetic returns of step 1. Nothing here imports the app's database or settings.
"""

"""Session 16 — evaluation of the deployed system.

``eval/`` is deliberately separate from ``evals/`` (Session 11). ``evals/``
measures the pipeline's output quality in-process (actor/ACB contract, EUR /
weeks / phases); ``eval/`` measures the *deployed* system end to end — golden
set against the live service, plus the production monitor that reads its logs.
See ``docs/evaluation.md`` for the full comparison.
"""

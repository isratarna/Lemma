"""Slide explanations: one slide deck re-explained in easier language, as PDF, HTML or PPTX.

- ``styles``: the explanation styles a student can pick, and the output formats.
- ``generate``: the AI writes explanation slides grouped by topic, each citing the original
  slides it explains; then code checks coverage (every slide explained or skipped with a
  reason) and accuracy (formulas copied exactly, plus an AI review against the slides).
- ``render``: the explanation deck as PDF, HTML and PPTX.
- ``jobs``: the background job that runs all of that.
"""

"""Past-paper intelligence: question segmentation, topic mapping, reference answers with the
verifier, topic trends and the slide errata list. See api/docs/papers-and-study.md.

Modules:

* ``meta``: year / term / exam type guessed from the filename and the paper's text.
* ``segment``: the ``segment_paper`` job (LLM, with a regex segmenter as the fallback).
* ``mapping``: question -> topic mapping (hybrid search candidates + fast-tier LLM).
* ``labels`` / ``eval``: hand-label export/import and the mapping accuracy / F1 maths.
* ``answers``: grounded reference answers, re-checked by ``app.verifier``.
* ``trends``: past-paper topic trends and the backtest over the stored questions.
* ``errata``: the ``check_slides`` job and the errata list for the lecturer.
"""

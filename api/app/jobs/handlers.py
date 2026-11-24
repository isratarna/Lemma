"""Import every module that registers job handlers (API and worker both import this).

Order matters: ``app.papers.jobs`` wraps the ``ingest_document`` handler of
``app.ingest.jobs`` (to queue past-paper segmentation), so it comes after it.
"""

import app.explain.jobs
import app.ingest.jobs
import app.notecheck.jobs
import app.notes.jobs
import app.papers.jobs
import app.quiz.jobs  # noqa: F401

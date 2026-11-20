"""Import every module that registers job handlers (API and worker both import this)."""

import app.ingest.jobs
import app.notes.jobs  # noqa: F401

# api/scripts

Command line tools that talk to a running Lemma API. Run them from `api/` with the api
virtualenv.

## seed_demo.py: the public demo course

Builds the demo course from **MIT OpenCourseWare** and uploads it through the normal upload
route (`POST /courses/{id}/documents`), so storage, ingestion, slide splitting, topics and past
paper segmentation all run as they do for a student. The PDFs are downloaded from ocw.mit.edu
when the script runs, and are never committed.

```bash
cd api
python scripts/seed_demo.py --dry-run                  # list every file and its resolved PDF URL
python scripts/seed_demo.py --dry-run --no-resolve     # the same without any network access
python scripts/seed_demo.py --limit 2                  # a small trial: 2 decks and 2 exams
python scripts/seed_demo.py                            # 6.041: 25 decks + 9 exams, to localhost:8000
python scripts/seed_demo.py --course 18.05             # the fallback course: 27 decks + 3 exams
python scripts/seed_demo.py --api-url https://api.example.com --token "$LEMMA_TOKEN"
```

| Option | Meaning |
|---|---|
| `--course 6.041\|18.05` | Which OCW course (default 6.041, the primary pick in `docs/research/public-dataset.md`) |
| `--dry-run` | List the files and URLs; upload nothing (`--no-resolve` skips even the OCW page fetches) |
| `--limit N` | At most N slide decks and N exams |
| `--with-practice` | Also upload the practice exams (18.05 only) |
| `--api-url`, `--token` | The Lemma API (default `$LEMMA_API_URL` or `http://localhost:8000`) and a Supabase access token (default `$LEMMA_TOKEN`; not needed with `AUTH_MODE=dev`) |
| `--generate` | Also start study notes and reference answers (these call the AI model) |
| `--resume COURSE_ID` | Add the files that are missing from an existing course (after a failure) |
| `--title` | Course title in Lemma |
| `--solutions-dir DIR` | Only download the official solutions to DIR, for hand-making gold answers for [eval/](../../eval/README.md). They are never uploaded: they would be parsed as exam questions |
| `--timeout` | Seconds to wait for each group of documents to be processed (default 1800) |

What it does, in order: create the course, download and upload the slide decks, wait until they
are processed and topics exist, upload the exams (they are mapped to those topics), wait, then
print a summary. The OCW resource pages link their PDFs under content-hash names, so each
real URL is read from the page at run time. Exam file names are chosen so that the year, term
and exam type are guessed correctly from them (`6041_quiz1_spring_2009.pdf`).

At the end it prints the course id:

```
DEMO_COURSE_IDS=<uuid>
```

Put that in the API's environment **after** seeding is done. A demo course is read-only for
everyone, the owner included, so nothing can be added to it afterwards (use `--resume` before
you set the variable).

### Licence and attribution

The material is CC BY-NC-SA 4.0: credit MIT OCW and the authors, say what was changed, share
derived works under the same licence, and keep it non-commercial. The script prints the
attribution text to show with the demo. **The courses table has no `description` field yet**,
so the text cannot be stored on the course: the script sends `description` anyway, and says in
its output when the API did not keep it. To close the gap, add a nullable `description` to the
Course model, the `CourseCreate` and `Course` schemas and a migration, then show it in the demo
banner. The course title already names MIT OCW.

### Tests

```bash
python -m pytest scripts/tests      # ocw.mit.edu mocked, real app on a temp database, offline
python -m ruff check scripts
```

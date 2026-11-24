"""Render the report dict (``report.json``) as Markdown (``report.md``)."""

from typing import Any


def _s(report: dict[str, Any], name: str) -> dict[str, Any] | None:
    return report.get("sections", {}).get(name)


def _ok(section: dict[str, Any] | None) -> bool:
    return bool(section) and section.get("status") == "ok"


def _why(section: dict[str, Any] | None) -> str:
    if section is None:
        return "not run"
    if section.get("status") == "skipped":
        return f"not run: {section.get('reason', '')}"
    if section.get("status") == "error":
        return f"failed: {section.get('error', '')}"
    return ""


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return out + [""]


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:g}%"


def _usd(value: float | None) -> str:
    return "-" if value is None else f"${value:,.4f}"


# -- headline -------------------------------------------------------------------------------


def _headline(report: dict[str, Any]) -> list[str]:
    rows: list[list[Any]] = []
    cov, base = _s(report, "coverage"), _s(report, "baseline")
    rows.append(
        [
            "Coverage: slides cited by the notes (target 100%)",
            _pct(cov["percent_cited"]) if _ok(cov) else _why(cov),
            _pct(base["coverage"]["percent_cited"]) if _ok(base) else _why(base),
            f"{cov['cited']} of {cov['slides_with_text']} slides with text; "
            f"{cov['missing']} missing, {cov['skipped_with_reason']} skipped with a reason"
            if _ok(cov)
            else "",
        ]
    )
    ans = _s(report, "answers")
    if _ok(ans):
        arms = ans["arms"]
        plain = arms.get("plain_chat")
        on, off = arms["lemma_verifier_on"], arms["lemma_verifier_off"]
        n = ans["n"]
        rows.append(
            [
                "Answer correctness, verifier on",
                f"{_pct(on['percent'])} ({on['correct']}/{n})",
                f"{_pct(plain['percent'])} ({plain['correct']}/{n})" if plain else "-",
                "plain chat has no verifier",
            ]
        )
        rows.append(
            [
                "Answer correctness, verifier off",
                f"{_pct(off['percent'])} ({off['correct']}/{n})",
                "-",
                f"verifier effect: {ans['ablations']['verifier_effect_with_rag']['points']:+g} points",
            ]
        )
    else:
        rows.append(["Answer correctness", _why(ans), "", ""])
    cit = _s(report, "citations")
    scored = cit.get("scored") if _ok(cit) else None
    if scored:
        sys_ = scored["systems"]

        def cp(name: str) -> str:
            e = sys_.get(name)
            if not e or not e["judged"]:
                return "-"
            lo, hi = e["ci95_percent"]
            return f"{_pct(e['strict_precision_percent'])} ({e['judged']} judged, 95% CI {lo:g}-{hi:g}%)"

        rows.append(["Citation precision (strict, hand-judged)", cp("lemma"), cp("plain_chat"), ""])
    elif _ok(cit):
        rows.append(
            [
                "Citation precision (hand-judged)",
                f"{cit['rows']} rows exported, not judged yet",
                "",
                "see Citation precision below",
            ]
        )
    else:
        rows.append(["Citation precision (hand-judged)", _why(cit), "", ""])
    mp = _s(report, "mapping")
    rows.append(
        [
            "Question to topic mapping",
            f"top-1 {_pct(100 * mp['top1_accuracy'])}, micro-F1 {mp['micro_f1']:.3f}, "
            f"macro-F1 {mp['macro_f1']:.3f} ({mp['n_questions']} questions)"
            if _ok(mp)
            else _why(mp),
            "",
            "",
        ]
    )
    ocr = _s(report, "ocr")
    if _ok(ocr):
        ocr_pages = ocr["ocr_pages"]
        text = (
            f"OCR pages: {ocr_pages['mean_cer']:.3f} mean CER ({ocr_pages['pages']} pages)"
            if ocr_pages
            else f"no OCR pages; text layer {ocr['all_pages']['mean_cer']:.3f} CER"
        )
    else:
        text = _why(ocr)
    rows.append(["OCR character error rate", text, "", ""])
    cost = _s(report, "cost")
    if _ok(cost):
        cp_ = cost["course_processing"]
        rows.append(
            [
                "Cost and time to process the course",
                f"{_usd(cp_['cost_usd'])}, {cp_['job_wall_seconds']:g} s of jobs",
                "",
                f"{cp_['slides']} slides; {_usd(cp_['cost_usd_per_100_slides'])} per 100 slides",
            ]
        )
    else:
        rows.append(["Cost and time to process the course", _why(cost), "", ""])
    bt = _s(report, "backtest")
    if _ok(bt):
        v = bt["variants"][bt["headline"]]
        rows.append(
            [
                f"Topic prediction (rolling, top {v['k']})",
                f"precision {v['mean_precision']:.2f}, recall {v['mean_recall']:.2f}",
                "",
                f"most-frequent baseline {v['baseline_mean_precision']:.2f}, "
                f"random {v['random_mean_precision']:.2f} ({bt['headline']})",
            ]
        )
    else:
        rows.append(["Topic prediction (rolling backtest)", _why(bt), "", ""])
    return _table(["Metric", "Lemma", "Plain chat", "Note"], rows)


# -- sections -------------------------------------------------------------------------------


def _coverage(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    out = [
        f"- Cited: **{sec['cited']}** of {sec['slides_with_text']} slides with text "
        f"(**{sec['percent_cited']:g}%**); {sec['total_slides']} slides in total.",
        f"- Skipped with a reason: {sec['skipped_with_reason']}. No text extracted: "
        f"{sec['no_text']}. **Silently missing: {sec['missing']}**.",
        f"- Cited or skipped with a reason: {sec['percent_accounted_for']:g}%.",
        f"- Invalid citations the app dropped: {sec['invalid_citations_dropped']}.",
        "",
    ]
    if sec["missing_slides"]:
        out += ["Missing: " + ", ".join(sec["missing_slides"]), ""]
    if sec["skipped_slides"]:
        out += ["Skipped on purpose:", ""] + [
            f"- {s['slide']}: {s['reason']}" for s in sec["skipped_slides"]
        ]
        out.append("")
    return out


def _mapping(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    out = [
        f"Labels: {sec['labels_source']}. {sec['n_questions']} labelled leaf questions, "
        f"{sec['n_predicted']} got a prediction (confidence at least {sec['min_confidence']:g}).",
        "",
    ]
    out += _table(
        ["Measure", "Value"],
        [
            ["Top-1 accuracy", f"{100 * sec['top1_accuracy']:.1f}%"],
            ["Exact match (whole set)", f"{100 * sec['exact_match']:.1f}%"],
            ["Jaccard", f"{sec['jaccard']:.3f}"],
            [
                "Micro precision / recall / F1",
                f"{sec['micro_precision']:.3f} / {sec['micro_recall']:.3f} / {sec['micro_f1']:.3f}",
            ],
            [
                "Macro precision / recall / F1",
                f"{sec['macro_precision']:.3f} / {sec['macro_recall']:.3f} / {sec['macro_f1']:.3f}",
            ],
        ],
    )
    imp = sec.get("import")
    if imp:
        out.append(
            f"Label import: matched {imp['matched']}, unmatched {len(imp['unmatched'])}, "
            f"unknown topics {imp['unknown_topics'] or 'none'}."
        )
        out.append("")
    out += ["Per topic (by number of labelled questions):", ""]
    out += _table(
        ["Topic", "Support", "Predicted", "Precision", "Recall", "F1"],
        [
            [
                t["name"],
                t["support"],
                t["predicted"],
                f"{t['precision']:.2f}",
                f"{t['recall']:.2f}",
                f"{t['f1']:.2f}",
            ]
            for t in sec["per_topic"]
        ],
    )
    out += [f"_{sec['note']}_", ""]
    return out


def _answers(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    names = {
        "lemma_verifier_off": "Lemma, verifier off (RAG)",
        "lemma_verifier_on": "Lemma, verifier on (RAG)",
        "no_rag_verifier_off": "No retrieval, verifier off",
        "no_rag_verifier_on": "No retrieval, verifier on",
        "plain_chat": "Plain chat (whole course in the prompt, no verifier)",
    }
    out = [f"{sec['n']} gold questions from {sec['gold_file']}.", ""]
    out += _table(
        ["Arm", "Correct", "%", "95% CI", "No final answer"],
        [
            [
                names[a],
                f"{v['correct']}/{v['n']}",
                f"{v['percent']:g}",
                f"{v['ci95_percent'][0]:g}-{v['ci95_percent'][1]:g}",
                v["no_final_answer"],
            ]
            for a, v in sec["arms"].items()
        ],
    )
    ab = sec["ablations"]
    v1, v0 = ab["verifier_effect_with_rag"], ab["verifier_effect_without_rag"]
    out += [
        "**Ablations**",
        "",
        f"- Verifier (with RAG): {v1['off']:g}% -> {v1['on']:g}% ({v1['points']:+g} points; "
        f"{v1['wrong_to_right']} wrong answers fixed, {v1['right_to_wrong']} right answers overturned).",
        f"- Verifier (no RAG): {v0['off']:g}% -> {v0['on']:g}% ({v0['points']:+g} points; "
        f"{v0['wrong_to_right']} fixed, {v0['right_to_wrong']} overturned).",
        f"- RAG (verifier off): {ab['rag_effect_verifier_off']['without_rag']:g}% -> "
        f"{ab['rag_effect_verifier_off']['with_rag']:g}% "
        f"({ab['rag_effect_verifier_off']['points']:+g} points).",
        f"- RAG (verifier on): {ab['rag_effect_verifier_on']['without_rag']:g}% -> "
        f"{ab['rag_effect_verifier_on']['with_rag']:g}% "
        f"({ab['rag_effect_verifier_on']['points']:+g} points).",
    ]
    if "lemma_vs_plain_chat" in ab:
        p = ab["lemma_vs_plain_chat"]
        out.append(
            f"- Lemma (verifier on) vs plain chat: {p['lemma_verifier_on']:g}% vs "
            f"{p['plain_chat']:g}% ({p['points']:+g} points)."
        )
    out.append("")
    ver = sec["verifier"]
    out += [
        f"Verifier verdicts on the Lemma arm: {ver['verdicts_with_rag']} "
        f"({ver['unverifiable_percent']:g}% unverifiable). Sandbox: {ver['sandbox']}.",
        "",
    ]
    sp = sec["spend"]
    out += _table(
        ["Step", "Cost", "Seconds", "Model calls"],
        [[k, _usd(v["cost_usd"]), v["seconds"], v["model_calls"]] for k, v in sp.items()],
    )
    if sec["problems"]:
        out += ["Gold items that could not be used:", ""] + [
            f"- {p['id']}: {p['problem']}" for p in sec["problems"]
        ]
        out.append("")
    out += ["Per question (gold, then each arm's final answer; ok/WRONG):", ""]
    arms = list(sec["arms"])
    out += _table(
        ["Id", "Gold", *arms],
        [
            [
                r["id"],
                r["gold"],
                *[
                    f"{r['arms'][a]['final']} ({'ok' if r['arms'][a]['correct'] else 'WRONG'})"
                    for a in arms
                ],
            ]
            for r in sec["items"]
        ],
    )
    out += [f"_{sec['note']}_", ""]
    return out


def _baseline(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    out = [
        f"The plain chat got {sec['slides_in_prompt']} of {sec['slides_with_text']} slides with "
        f"text ({sec['prompt_chars']:,} characters) and wrote {sec['points']} note points, "
        f"{sec['points_without_citation']} with no valid citation, {sec['invalid_citations']} "
        "citations to slide numbers that do not exist.",
        f"- Coverage: **{sec['coverage']['percent_cited']:g}%** of slides with text cited "
        f"({sec['coverage']['never_cited']} never cited).",
        f"- Cost of the notes call: {_usd(sec['cost']['usd'])}, {sec['cost']['seconds']:g} s.",
        "",
    ]
    out += [f"- {n}" for n in sec["notes"]]
    return out + [""]


def _citations(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    out = [
        f"{sec['rows']} (claim, slide) pairs sampled blind: {sec['sampled']} (pools: {sec['pool']}). "
        f"File: `{sec['csv']}`.",
        "",
        sec["instructions"],
        "",
    ]
    scored = sec.get("scored")
    if not scored:
        return out + ["_Not judged yet._", ""]
    out += _table(
        [
            "System",
            "Judged",
            "Supported",
            "Partial",
            "Unsupported",
            "Strict precision",
            "95% CI",
            "With partial credit",
        ],
        [
            [
                name,
                e["judged"],
                e["supported"],
                e["partial"],
                e["unsupported"],
                _pct(e["strict_precision_percent"]),
                f"{e['ci95_percent'][0]:g}-{e['ci95_percent'][1]:g}%",
                _pct(e["precision_percent"]),
            ]
            for name, e in scored["systems"].items()
        ],
    )
    for name, e in scored["systems"].items():
        if e["unjudged"]:
            out.append(f"- {name}: {e['unjudged']} rows left blank.")
        if e["unrecognised"]:
            out.append(f"- {name}: unrecognised values (use y, p or n): {e['unrecognised']}")
    return out + [""]


def _ocr(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    rows = []
    for label, key in (
        ("All pages", "all_pages"),
        ("OCR pages", "ocr_pages"),
        ("Text-layer pages", "text_layer_pages"),
    ):
        e = sec[key]
        if e:
            rows.append(
                [label, e["pages"], f"{e['mean_cer']:.4f}", f"{e['micro_cer']:.4f}", e["ref_chars"]]
            )
    out = _table(["Group", "Pages", "Mean CER", "Micro CER", "Reference chars"], rows)
    if sec.get("note"):
        out += [f"_{sec['note']}_", ""]
    out += _table(
        ["Document", "Page", "OCR used", "CER"],
        [[p["document"], p["page"], p["ocr_used"], f"{p['cer']:.4f}"] for p in sec["pages"]],
    )
    if sec["unmatched"]:
        out += ["Ground-truth files not matched:", ""] + [f"- {u}" for u in sec["unmatched"]] + [""]
    return out


def _cost(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    c = sec["course_processing"]
    out = _table(
        ["Measure", "Value"],
        [
            ["Cost to process the course", _usd(c["cost_usd"])],
            [
                "Model calls / input / output tokens",
                f"{c['model_calls']} / {c['input_tokens']:,} / {c['output_tokens']:,}",
            ],
            ["Time inside model calls", f"{c['model_seconds']:g} s"],
            ["Wall time of finished jobs", f"{c['job_wall_seconds']:g} s"],
            [
                "Per 100 slides",
                f"{_usd(c['cost_usd_per_100_slides'])}, {c['job_seconds_per_100_slides']:g} s",
            ],
        ],
    )
    if sec["jobs"]:
        out += _table(
            ["Job kind", "Jobs", "Seconds"],
            [[k, v["jobs"], v["seconds"]] for k, v in sec["jobs"].items()],
        )
    out += _table(
        ["Purpose (all time)", "Calls", "Cache hits", "Cost", "Model seconds"],
        [
            [p, v["calls"], v["cache_hits"], _usd(v["cost_usd"]), v["model_seconds"]]
            for p, v in sec["by_purpose_all_time"].items()
        ],
    )
    ev = sec["evaluation_itself"]
    out += [
        f"This evaluation's own spend: {_usd(ev.get('cost_usd'))} over {int(ev.get('calls', 0))} model calls.",
        "",
        f"_{sec['note']}_",
        "",
    ]
    return out


def _backtest(sec: dict[str, Any] | None) -> list[str]:
    if not _ok(sec):
        return [_why(sec), ""]
    out: list[str] = []
    for name, v in sec["variants"].items():
        out += [
            f"**{name}** (top {v['k']}, {v['mode']}, {v['papers_used']} papers)",
            "",
        ]
        out += _table(
            ["", "Precision", "Recall"],
            [
                ["Lemma prediction", f"{v['mean_precision']:.3f}", f"{v['mean_recall']:.3f}"],
                [
                    "Most-frequent-topics baseline",
                    f"{v['baseline_mean_precision']:.3f}",
                    f"{v['baseline_mean_recall']:.3f}",
                ],
                ["Random", f"{v['random_mean_precision']:.3f}", "-"],
            ],
        )
        out += _table(
            ["Held-out paper", "Trained on", "Predicted", "Actual", "Hits", "Precision"],
            [
                [
                    f["paper"],
                    f["train_papers"],
                    ", ".join(f["predicted"]),
                    ", ".join(f["actual"]),
                    f["hits"],
                    f"{f['precision']:.2f}",
                ]
                for f in v["folds"]
            ],
        )
        if v["skipped_papers"]:
            out += ["Skipped papers: " + "; ".join(v["skipped_papers"]), ""]
    out += [f"_{sec['note']}_", ""]
    return out


def render_markdown(report: dict[str, Any]) -> str:
    meta = report["meta"]
    lines = [
        f"# Lemma evaluation: {meta['course_title']}",
        "",
        f"- Run: {meta['timestamp']}",
        f"- Course: `{meta['course_id']}`",
        f"- Model: {meta['llm']['smart_model']} / {meta['llm']['fast_model']} "
        f"(provider {meta['llm']['provider']})",
        f"- Command: `{meta['command']}`",
        "",
    ]
    for w in report.get("warnings", []):
        lines += [f"> **Warning:** {w}", ""]
    lines += ["## Headline", ""] + _headline(report)
    parts = (
        ("Coverage", _coverage, "coverage"),
        ("Question to topic mapping", _mapping, "mapping"),
        ("Answer correctness and ablations", _answers, "answers"),
        ("Plain-chat baseline", _baseline, "baseline"),
        ("Citation precision", _citations, "citations"),
        ("OCR character error rate", _ocr, "ocr"),
        ("Cost and latency", _cost, "cost"),
        ("Topic-prediction backtest", _backtest, "backtest"),
    )
    for title, fn, name in parts:
        lines += [f"## {title}", ""] + fn(_s(report, name))
    errors = [
        (name, sec["error"])
        for name, sec in report["sections"].items()
        if sec.get("status") == "error"
    ]
    if errors:
        lines += ["## Errors", ""] + [f"- {n}: {e}" for n, e in errors] + [""]
    return "\n".join(lines).rstrip() + "\n"

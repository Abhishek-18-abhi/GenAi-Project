"""Phase 7 Student & Examination Mode — Study Center."""

from datetime import date, timedelta
from time import monotonic

import streamlit as st
from utils.api_client import api_optional, api_try

STUDY_KINDS = {
    "notes": "Study notes",
    "concepts": "Core concepts",
    "definitions": "Definitions",
    "formulas": "Formulas",
    "mindmap": "Mindmap",
    "revision": "Quick revision & important questions",
    "beginner": "Beginner guide",
    "advanced": "Advanced guide",
    "marks": "Mark-wise answers",
}

MARKS_OPTIONS = [2, 5, 8, 10]


def _items(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "materials", "cards", "plans", "attempts", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


def _material_lines(obj, depth=0):
    """Convert the API's nested sections, page references and map branches to Markdown."""
    if isinstance(obj, list):
        for item in obj:
            yield from _material_lines(item, depth)
    elif isinstance(obj, dict):
        page = obj.get("page_number") or obj.get("page")
        pages = obj.get("pages") or []
        source = f" (p. {page})" if page else f" (pp. {', '.join(map(str, pages))})" if pages else ""
        if obj.get("heading") or obj.get("root"):
            yield "## " + str(obj.get("heading") or obj["root"]) + source
        labels = ("label", "term", "question", "definition", "expression", "text", "summary", "detail", "plain_tip", "context", "status")
        text = " · ".join(str(obj[k]) for k in labels if isinstance(obj.get(k), str))
        if not text and isinstance(obj.get("topic"), str) and obj.get("priority"):
            text = obj["topic"]
        if obj.get("status") and obj.get("topic"):
            text = f"{obj['topic']} · {text}"
        if text:
            if obj.get("frequency"):
                text += f" · {obj['frequency']}×"
            if obj.get("priority"):
                text += f" · {obj['priority']} priority"
            yield "  " * depth + "- " + text + source
            if obj.get("evidence"):
                yield "  " * (depth + 1) + "- " + obj["evidence"]
            for ref in obj.get("matches", []) + obj.get("occurrences", []):
                yield f"  - {ref['filename']} (p. {ref['page_number']})"
        for field in ("sections", "points", "bullets", "children", "concepts", "definitions", "formulas", "topics", "clusters"):
            if isinstance(obj.get(field), list):
                yield from _material_lines(obj[field], depth + int(bool(text)))
        if obj.get("important_questions"):
            yield "## Important practice questions"
            if obj.get("priority_basis"):
                yield obj["priority_basis"]
            yield from _material_lines(obj["important_questions"])
        if obj.get("disclaimer"):
            yield str(obj["disclaimer"])
    elif isinstance(obj, str):
        yield "  " * depth + "- " + obj


def _extract_text(payload: dict) -> str:
    if isinstance(payload.get("content"), dict):
        return "\n".join(_material_lines(payload["content"]))

    for key in ("content", "markdown", "text", "result", "mindmap", "body"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _safe_filename(name: str, fallback: str = "study-material") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in name.strip().lower())
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return (cleaned or fallback) + ".md"


st.title("Study Center")
st.caption("Notes, mindmaps, syllabus coverage, PYQ analysis, mock exams, flashcards, and study plans.")

raw_docs = api_optional("GET", "documents", default=[])
docs = [d for d in _items(raw_docs) if d.get("status") == "ready" and d.get("id")]
doc_labels = {str(d["id"]): str(d.get("filename") or d["id"]) for d in docs}


def _doc_picker(label: str, key: str, allow_none: bool = False) -> str | None:
    if not doc_labels:
        st.info("Upload a PDF in the Library and wait until indexing finishes.")
        st.page_link("pages/2_Dashboard.py", label="Go to Library")
        return None
    keys = list(doc_labels)
    if allow_none:
        return st.selectbox(
            label,
            [None, *keys],
            format_func=lambda k: "All / none" if k is None else doc_labels.get(str(k), str(k)),
            key=key,
        )
    return st.selectbox(
        label,
        keys,
        format_func=lambda k: doc_labels.get(str(k), str(k)),
        key=key,
    )


tab_overview, tab_notes, tab_syllabus, tab_exams, tab_cards = st.tabs(
    [
        "Overview",
        "Notes & Guides",
        "Syllabus & PYQ",
        "Mock Exams & Viva",
        "Flashcards & Planner",
    ]
)

with tab_overview:
    overview = api_optional("GET", "study/overview", default=None)
    if not isinstance(overview, dict):
        st.info("Study Mode overview is not available yet. You can still browse once the Study API is active.")
        overview = {}

    due_count = overview.get("due_cards", overview.get("due_flashcards", 0))
    avg_score = overview.get("avg_exam_score", overview.get("average_score"))
    streak = overview.get("streak_days", overview.get("streak", 0))
    weak_topics = overview.get("weak_topics") or []
    achievements = overview.get("achievements") or []

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Due flashcards", int(due_count or 0))
    c2.metric(
        "Avg exam score",
        f"{float(avg_score):.0f}%" if isinstance(avg_score, (int, float)) else "—",
    )
    c3.metric("Study streak", f"{int(streak or 0)} days")
    c4.metric("Weak topics", len(weak_topics))

    recommendation = overview.get("recommended_next") or {}
    if recommendation.get("label"):
        st.text(recommendation["label"])
        st.caption(recommendation.get("reason", ""))

    if overview.get("active_plans"):
        st.subheader("Daily goals")
        for plan in overview["active_plans"]:
            topics = plan.get("topics") or []
            completed = set(plan.get("completed_topics") or [])
            done = sum(topic in completed for topic in topics)
            st.text(f"{plan['subject']} · {done}/{len(topics)} topics complete")
            if topics:
                st.progress(done / len(topics))
            for day in plan.get("schedule", []):
                if day["date"] == date.today().isoformat():
                    st.text(f"Today · {day['minutes']} min · {', '.join(day['topics'])}")

    left, right = st.columns(2)
    with left:
        st.subheader("Weak topics")
        if not weak_topics:
            st.caption("No weak topics flagged yet.")
        for topic in weak_topics:
            if isinstance(topic, dict):
                name = topic.get("topic") or topic.get("name") or "Topic"
                score = topic.get("score", topic.get("accuracy"))
                label = f"{name} ({score}%)" if score is not None else str(name)
                st.markdown(f"- {label}")
            else:
                st.markdown(f"- {topic}")

    with right:
        st.subheader("Achievements")
        if not achievements:
            st.caption("Complete quizzes and reviews to earn achievements.")
        for ach in achievements:
            if isinstance(ach, dict):
                title = ach.get("title") or ach.get("name") or "Badge"
                desc = ach.get("description") or ""
                with st.container(border=True):
                    st.markdown(f"**{title}**")
                    if "earned" in ach:
                        st.caption("Earned" if ach["earned"] else f"In progress · {ach['progress']}/{ach['target']}")
                    if desc:
                        st.caption(desc)
            else:
                st.badge(str(ach), color="green")

    st.subheader("Saved study materials")
    materials = overview.get("materials")
    if materials is None:
        materials = overview.get("saved_materials")
    if materials is None:
        materials = _items(api_optional("GET", "study/materials", default=[]))
    if not materials:
        st.caption("Generated notes, guides, and mindmaps will appear here.")
    for item in materials:
        mid = str(item.get("id") or "")
        title = str(item.get("title") or item.get("topic") or STUDY_KINDS.get(str(item.get("kind")), "Study material"))
        kind = str(item.get("kind") or "notes")
        body = _extract_text(item)
        created = str(item.get("created_at") or "")[:10]
        with st.container(border=True):
            a, b, c = st.columns([4, 1.5, 1], vertical_alignment="center")
            a.markdown(f"**{title}**")
            meta = f"{STUDY_KINDS.get(kind, kind)}" + (f" · {created}" if created else "")
            a.caption(meta)
            b.download_button(
                "Download .md",
                body or title,
                file_name=_safe_filename(title),
                mime="text/markdown",
                key=f"dl_mat_{mid or title}",
            )
            if mid and c.button("Delete", key=f"del_mat_{mid}"):
                ok, _, err = api_try("DELETE", f"study/materials/{mid}")
                if ok:
                    st.rerun()
                else:
                    st.warning(err or "Could not delete study material.")

with tab_notes:
    st.subheader("Generate notes & study guides")
    st.caption("For exam prep, choose Quick revision for practice questions or Mark-wise answers for an outline. Guides use excerpts from your PDF.")
    did = _doc_picker("Source PDF", key="study_notes_doc")
    col1, col2 = st.columns(2)
    kind = col1.selectbox(
        "Guide type",
        list(STUDY_KINDS),
        format_func=STUDY_KINDS.get,
        key="study_notes_kind",
    )
    marks = None
    if kind == "marks":
        marks = col2.selectbox("Marks weightage", MARKS_OPTIONS, key="study_notes_marks")
    topic = st.text_input("Topic (optional)", placeholder="e.g., Neural networks or Chapter 3", key="study_notes_topic", max_chars=120)

    if st.button("Generate guide", type="primary", disabled=not did, key="study_generate_btn"):
        payload: dict = {"document_id": did, "kind": kind}
        if topic.strip():
            payload["topic"] = topic.strip()
        if marks is not None:
            payload["marks"] = marks
        with st.spinner("Generating study material…"):
            ok, res, err = api_try("POST", "study/generate", json=payload)
        if ok and isinstance(res, dict):
            st.session_state["study_generated"] = {
                "title": res.get("title") or f"{STUDY_KINDS[kind]}" + (f" — {topic.strip()}" if topic.strip() else ""),
                "kind": res.get("kind") or kind,
                "content": _extract_text(res),
                "structure": res.get("content"),
            }
        else:
            st.warning(err or "Study generation endpoint is not available.")

    generated = st.session_state.get("study_generated")
    if isinstance(generated, dict) and generated.get("content"):
        st.divider()
        st.subheader(generated.get("title") or "Generated study guide")
        content = str(generated["content"])
        structure = generated.get("structure")
        if generated.get("kind") == "mindmap" and isinstance(structure, dict):
            st.text(structure.get("root", "Mindmap"))
            for branch in structure.get("children", []):
                with st.expander(f"{branch['label']} · p. {branch['page']}"):
                    for leaf in branch.get("children", []):
                        st.text(leaf["label"])
        elif generated.get("kind") == "mindmap":
            st.code(content, language="mermaid" if "graph" in content or "mindmap" in content else "markdown")
        elif isinstance(structure, dict):
            st.text(content)
        else:
            st.markdown(content)
        st.download_button(
            "Download Markdown",
            content,
            file_name=_safe_filename(str(generated.get("title") or "study-guide")),
            mime="text/markdown",
            key="study_generated_dl",
        )

with tab_syllabus:
    s_col, p_col = st.columns(2)

    with s_col:
        st.subheader("Syllabus mapper")
        syl_doc = _doc_picker("Syllabus document", key="study_syl_doc")
        references = st.multiselect(
            "Reference documents", [d for d in doc_labels if d != syl_doc],
            format_func=doc_labels.get, max_selections=10, key="study_references",
        )
        if st.button("Map syllabus", type="primary", disabled=not references, key="study_syl_btn"):
            with st.spinner("Mapping syllabus…"):
                ok, res, err = api_try(
                    "POST", "study/syllabus-map",
                    json={"syllabus_document_id": syl_doc, "reference_document_ids": references},
                )
            if ok:
                st.session_state["study_syl_result"] = (syl_doc, references, res["content"])
            else:
                st.warning(err)
        saved = st.session_state.get("study_syl_result")
        if saved and saved[:2] == (syl_doc, references):
            coverage = saved[2]
            for col, key in zip(st.columns(3), ["covered", "partial", "missing"]):
                col.metric(key.title(), coverage["summary"][key])
            for row in coverage["topics"]:
                st.text(f"{row['topic']} · {row['status'].title()}")
                for ref in row.get("matches", []):
                    st.text(f"{ref['filename']} · p. {ref['page_number']}")
            st.caption(coverage.get("disclaimer", ""))

    with p_col:
        st.subheader("PYQ analyzer")
        papers = st.multiselect(
            "Past papers", list(doc_labels), format_func=doc_labels.get,
            max_selections=10, key="study_papers",
        )
        if st.button("Analyze PYQs", type="primary", disabled=not papers, key="study_pyq_btn"):
            with st.spinner("Analyzing past papers…"):
                ok, res, err = api_try("POST", "study/pyq-analyze", json={"paper_document_ids": papers})
            if ok:
                st.session_state["study_pyq_result"] = (papers, res["content"])
            else:
                st.warning(err)
        saved = st.session_state.get("study_pyq_result")
        if saved and saved[0] == papers:
            analysis = saved[1]
            st.warning(analysis["disclaimer"])
            if analysis.get("topics"):
                st.dataframe(analysis["topics"], hide_index=True)
            for q in analysis["clusters"]:
                st.text(q["question"])
                st.caption(f"Frequency: {q['frequency']}× · Priority {q['priority']}")
                for ref in q.get("occurrences", []):
                    st.text(f"{ref['filename']} · p. {ref['page_number']}")
            if not analysis["clusters"]:
                st.caption("No matching questions detected.")


@st.fragment(run_every=1)
def _clock(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        st.rerun()
    seconds = int(remaining) + 1
    st.caption(f"Time remaining {seconds // 60:02d}:{seconds % 60:02d}")


with tab_exams:
    st.subheader("Mock exams & viva practice")
    exam_doc = _doc_picker("Source PDF", key="study_exam_doc")
    ec1, ec2, ec3 = st.columns(3)
    exam_type = ec1.selectbox(
        "Exam format",
        ["mock", "mcq", "short", "descriptive", "viva"],
        key="study_exam_type",
    )
    num_q = ec2.number_input("Questions", min_value=1, max_value=25, value=5, key="study_exam_count")
    difficulty = ec3.selectbox("Difficulty", ["easy", "medium", "hard"], index=1, key="study_exam_diff")
    minutes = st.number_input("Time limit (minutes)", min_value=1, max_value=240, value=15, key="study_minutes")

    if st.button("Generate mock exam", type="primary", disabled=not exam_doc, key="study_exam_gen_btn"):
        payload = {
            "document_id": exam_doc,
            "mode": exam_type,
            "count": int(num_q),
            "time_limit_minutes": minutes,
            "difficulty": difficulty,
        }
        with st.spinner("Creating mock exam…"):
            ok, res, err = api_try("POST", "study/exams/generate", json=payload)
        if ok and isinstance(res, dict):
            if res.get("questions") and res.get("exam_id"):
                st.session_state["study_active_exam"] = {
                    **payload, **res, "started": monotonic(),
                }
            elif res.get("questions"):
                st.warning("The exam has no grading ID. Please generate a new exam.")
            else:
                st.warning("Too little evidence to generate this exam.")
            st.session_state.pop("study_exam_result", None)
        else:
            st.warning(err or "Mock exam generator is not available.")

    active_exam = st.session_state.get("study_active_exam")
    if isinstance(active_exam, dict) and active_exam.get("questions"):
        st.divider()
        exam_id = active_exam["exam_id"]
        if len(active_exam["questions"]) < active_exam["count"]:
            st.caption(f"The PDF supports {len(active_exam['questions'])} of the {active_exam['count']} requested questions.")
        limit = active_exam["time_limit_minutes"] * 60
        deadline = active_exam["started"] + limit
        expired = monotonic() >= deadline
        if not expired:
            _clock(deadline)
        else:
            st.warning("Time expired. Grading your last saved responses.")
        st.markdown(f"**{active_exam.get('title') or 'Active mock exam'}**")
        answers: dict[str, str] = {}
        for idx, q in enumerate(active_exam["questions"], start=1):
            qid = str(q.get("id") or f"q{idx}")
            qtype = str(q.get("type") or "short").lower()
            prompt = str(q.get("question") or q.get("prompt") or f"Question {idx}")
            marks_label = f" ({q['marks']} marks)" if q.get("marks") else ""
            st.markdown(f"**Q{idx}.** {prompt}{marks_label}")
            options = q.get("choices") or q.get("options") or []
            answer_key = f"exam_ans_{exam_id}_{qid}"
            if answer_key not in st.session_state and active_exam.get("last_answers", {}).get(qid):
                st.session_state[answer_key] = active_exam["last_answers"][qid]
            if qtype == "mcq" and options:
                answers[qid] = st.radio(
                    f"Answer for Q{idx}",
                    options, index=None, disabled=expired,
                    key=answer_key,
                    label_visibility="collapsed",
                ) or ""
            else:
                answers[qid] = st.text_area(
                    f"Answer for Q{idx}",
                    placeholder="Type your response…", disabled=expired,
                    key=answer_key,
                    label_visibility="collapsed",
                    height=90,
                )

        if not expired:
            active_exam["last_answers"] = answers
        submit = st.button("Retry grading" if expired else "Submit exam", type="primary", key="study_exam_submit_btn")
        if submit or (expired and not active_exam.get("timed_out")):
            active_exam["timed_out"] = expired
            submit_payload = {"exam_id": exam_id, "answers": active_exam.get("last_answers", answers)}

            def close_unavailable_exam(status):
                if status in (404, 410):
                    st.session_state.pop("study_active_exam", None)
                    st.session_state["study_exam_notice"] = (
                        "The exam expired before grading. Generate another exam to try again."
                        if status == 410 else "Exam unavailable or already submitted. Check your attempt history."
                    )

            with st.spinner("Grading your answers…"):
                ok, res, err = api_try("POST", "study/exams/submit", json=submit_payload, on_http_error=close_unavailable_exam)
            if ok and isinstance(res, dict):
                res["prompts"] = {q["id"]: q.get("question") or q.get("prompt") for q in active_exam["questions"]}
                st.session_state["study_exam_result"] = res
                del st.session_state["study_active_exam"]
                st.rerun()
            elif "study_active_exam" not in st.session_state:
                st.rerun()
            else:
                st.warning(err or "Could not submit exam.")

    if notice := st.session_state.pop("study_exam_notice", None):
        st.warning(notice)

    exam_result = st.session_state.get("study_exam_result")
    if isinstance(exam_result, dict):
        st.divider()
        st.subheader("Score breakdown")
        score = exam_result.get("score", exam_result.get("obtained_marks", 0))
        total = exam_result.get("total", exam_result.get("total_marks", 0))
        pct = exam_result.get("percentage")
        r1, r2 = st.columns(2)
        r1.metric("Score", f"{score} / {total}" if total else str(score))
        r2.metric("Percentage", f"{float(pct):.0f}%" if pct is not None else "—")
        st.caption(exam_result.get("rubric", ""))
        for item in exam_result.get("breakdown") or exam_result.get("results") or []:
            with st.container(border=True):
                qlabel = item.get("question") or exam_result.get("prompts", {}).get(item.get("id")) or item.get("id") or "Question"
                awarded = item.get("score", item.get("marks_awarded"))
                max_m = item.get("max_marks", item.get("marks", 1))
                st.markdown(f"**{qlabel}**" + (f" — {awarded}/{max_m}" if awarded is not None and max_m is not None else ""))
                if item.get("expected"):
                    st.text(f"Your response: {item.get('given') or 'Unanswered'}")
                    st.text(f"Answer: {item['expected']}")
                    if item.get("explanation"):
                        st.text(item["explanation"])
                    st.text(f"Page {item['page_number']} · {item.get('evidence', '')}")
                    st.caption(item.get("rubric", ""))
                if item.get("feedback"):
                    st.caption(str(item["feedback"]))

    st.subheader("Attempt history")
    attempts = _items(api_optional("GET", "study/exams/attempts", default=[]))
    if not attempts:
        st.caption("No past exam attempts yet.")
    scores = {}
    for att in attempts:
        source = str(att.get("document_id") or "")
        if source in doc_labels and att.get("total"):
            scores.setdefault(source, []).append(100 * att["score"] / att["total"])
    if scores:
        st.caption("Performance by source PDF across recent attempts")
        for source, values in scores.items():
            st.text(f"{doc_labels[source]} · {len(values)} attempts · Average {sum(values)/len(values):.1f}% · Best {max(values):.1f}%")
    for att in attempts:
        with st.container(border=True):
            title = att.get("title") or att.get("exam_type") or "Mock exam"
            pct = round(100 * att["score"] / att["total"], 1) if att.get("total") else att.get("percentage")
            when = str(att.get("submitted_at") or att.get("created_at") or "")[:10]
            st.markdown(f"**{title}** — {pct}%" if pct is not None else f"**{title}**")
            if when:
                st.caption(when)

with tab_cards:
    fc_col, pl_col = st.columns(2)

    with fc_col:
        st.subheader("SM-2 Flashcards")
        if notice := st.session_state.pop("study_card_notice", None):
            st.success(notice)
        fc_doc = _doc_picker("Source PDF", key="study_fc_doc")
        fc_count = st.number_input("Number of cards", min_value=1, max_value=20, value=5, key="study_fc_count")
        if st.button("Generate flashcards", type="primary", disabled=not fc_doc, key="study_fc_gen_btn"):
            payload = {"document_id": fc_doc, "count": int(fc_count)}
            with st.spinner("Creating flashcards…"):
                ok, deck, err = api_try("POST", "study/flashcards/generate", json=payload)
            if ok and deck.get("created") == 0:
                st.info("No new cards. Existing cards keep their review dates.")
            elif ok:
                st.session_state["study_card_notice"] = f"Created {deck['created']} flashcards."
                st.rerun()
            else:
                st.warning(err or "Flashcard generator is not available.")

        due_cards = _items(api_optional("GET", "study/flashcards?due_only=true", default=[]))
        st.caption(f"{len(due_cards)} card(s) due for review")
        if not due_cards:
            st.info("No flashcards due right now.")
        else:
            card = due_cards[0]
            cid = str(card.get("id") or "")
            with st.container(border=True):
                st.markdown(f"**Q:** {card.get('prompt') or card.get('front') or card.get('question') or ''}")
                show_key = f"fc_show_{cid}"
                if st.toggle("Show answer", key=show_key):
                    st.markdown(f"**A:** {card.get('answer') or card.get('back') or ''}")
                    if card.get("page_number"):
                        st.text(f"{doc_labels.get(str(card.get('document_id')), 'Source')} · p. {card['page_number']} · {card.get('evidence', '')}")
                    st.caption("Rate recall quality (1 = forgot, 5 = easy)")
                    r_cols = st.columns(5)
                    for rating in range(1, 6):
                        if r_cols[rating - 1].button(str(rating), key=f"fc_rate_{cid}_{rating}", width="stretch"):
                            ok, review, err = api_try(
                                "POST",
                                f"study/flashcards/{cid}/review",
                                json={"rating": rating},
                            )
                            if ok:
                                if review.get("due_at"):
                                    st.session_state["study_card_notice"] = f"Next review on {review['due_at'][:10]}."
                                st.session_state.pop(show_key, None)
                                st.rerun()
                            else:
                                st.warning(err or "Could not save review.")

    with pl_col:
        st.subheader("Study planner")
        with st.expander("Create study plan", expanded=True):
            plan_title = st.text_input("Plan title", placeholder="e.g., Midterm prep", key="study_plan_title")
            exam_date = st.date_input("Exam date", value=date.today() + timedelta(days=14), key="study_plan_date")
            daily_goal = st.number_input("Daily goal (minutes)", min_value=10, max_value=600, value=45)
            plan_topics_raw = st.text_area(
                "Topics (one per line)",
                placeholder="Linear algebra\nProbability\nOptimization",
                height=90,
                key="study_plan_topics",
            )
            if st.button("Create plan", type="primary", key="study_plan_create_btn"):
                topics = [t.strip() for t in plan_topics_raw.splitlines() if t.strip()]
                if not plan_title.strip() or not topics:
                    st.warning("Provide a plan title and at least one topic.")
                else:
                    ok, _, err = api_try(
                        "POST",
                        "study/plans",
                        json={
                            "subject": plan_title.strip(),
                            "exam_date": exam_date.isoformat(),
                            "daily_goal_minutes": daily_goal,
                            "topics": topics,
                        },
                    )
                    if ok:
                        st.rerun()
                    else:
                        st.warning(err or "Could not create study plan.")

        plans = _items(api_optional("GET", "study/plans", default=[]))
        if not plans:
            st.caption("No study plans yet.")
        for plan in plans:
            pid = str(plan.get("id") or "")
            with st.container(border=True):
                h1, h2 = st.columns([4, 1], vertical_alignment="center")
                h1.markdown(f"**{plan.get('subject') or plan.get('title') or 'Study plan'}**")
                if plan.get("exam_date"):
                    h1.caption(f"Target: {str(plan['exam_date'])[:10]}")
                if pid and h2.button("Delete", key=f"plan_del_{pid}"):
                    ok, _, err = api_try("DELETE", f"study/plans/{pid}")
                    if ok:
                        st.rerun()
                    else:
                        st.warning(err or "Could not delete plan.")

                if plan.get("schedule"):
                    with st.expander("Daily schedule"):
                        for day in plan["schedule"]:
                            st.text(f"{day['date']} · {day['minutes']} min · {', '.join(day['topics'])}")
                completed_set = set(plan.get("completed_topics") or [])
                plan_items = plan.get("topics") or plan.get("items") or []
                for idx, entry in enumerate(plan_items):
                    if isinstance(entry, dict):
                        item_id = str(entry.get("id") or idx)
                        label = str(entry.get("topic") or entry.get("title") or f"Topic {idx + 1}")
                        done = bool(entry.get("completed") or entry.get("done") or label in completed_set)
                    else:
                        item_id = str(idx)
                        label = str(entry)
                        done = label in completed_set
                    checked = st.checkbox(label, value=done, key=f"plan_chk_{pid}_{item_id}")
                    if checked != done and pid:
                        next_completed = set(completed_set)
                        if checked:
                            next_completed.add(label)
                        else:
                            next_completed.discard(label)
                        ok, _, err = api_try(
                            "PATCH",
                            f"study/plans/{pid}",
                            json={"completed_topics": sorted(next_completed)},
                        )
                        if ok:
                            st.rerun()
                        else:
                            st.warning(err or "Could not update topic status.")

"""Phase 7 Student & Examination Mode — Study Center."""

from datetime import date, timedelta

import streamlit as st
from utils.api_client import api_optional, api_try

STUDY_KINDS = {
    "notes": "Study notes",
    "concepts": "Core concepts",
    "definitions": "Definitions",
    "formulas": "Formulas",
    "mindmap": "Mindmap",
    "revision": "Quick revision",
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


def _extract_text(payload: dict) -> str:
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

    due_count = overview.get("due_flashcards", overview.get("flashcards_due", 0))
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
    topic = st.text_input("Topic (optional)", placeholder="e.g., Neural networks or Chapter 3", key="study_notes_topic")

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
            }
        else:
            st.warning(err or "Study generation endpoint is not available.")

    generated = st.session_state.get("study_generated")
    if isinstance(generated, dict) and generated.get("content"):
        st.divider()
        st.subheader(generated.get("title") or "Generated study guide")
        content = str(generated["content"])
        if generated.get("kind") == "mindmap":
            st.code(content, language="mermaid" if "graph" in content or "mindmap" in content else "markdown")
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
        syl_doc = _doc_picker("Course PDF", key="study_syl_doc")
        syl_text = st.text_area(
            "Syllabus topics",
            placeholder="Paste syllabus or list one topic per line…",
            height=150,
            key="study_syl_text",
        )
        if st.button("Map syllabus", type="primary", disabled=not syl_doc, key="study_syl_btn"):
            if not syl_text.strip():
                st.warning("Enter at least one syllabus topic.")
            else:
                topics = [line.strip("- •\t ") for line in syl_text.splitlines() if line.strip()]
                with st.spinner("Mapping syllabus to document…"):
                    ok, res, err = api_try(
                        "POST",
                        "study/syllabus-map",
                        json={"document_id": syl_doc, "syllabus": syl_text.strip(), "topics": topics},
                    )
                if ok and isinstance(res, dict):
                    st.session_state["study_syl_result"] = res
                else:
                    st.warning(err or "Syllabus mapper is not available.")

        syl_res = st.session_state.get("study_syl_result")
        if isinstance(syl_res, dict):
            covered = syl_res.get("covered") or []
            partial = syl_res.get("partial") or []
            missing = syl_res.get("missing") or []
            m1, m2, m3 = st.columns(3)
            m1.metric("Covered", len(covered))
            m2.metric("Partial", len(partial))
            m3.metric("Missing", len(missing))
            for label, rows, color in [
                ("Covered", covered, "green"),
                ("Partial", partial, "orange"),
                ("Missing", missing, "red"),
            ]:
                if rows:
                    st.badge(label, color=color)
                    for row in rows:
                        if isinstance(row, dict):
                            name = row.get("topic") or row.get("name") or str(row)
                            note = row.get("note") or row.get("reason") or row.get("evidence") or ""
                            st.markdown(f"- **{name}**" + (f": {note}" if note else ""))
                        else:
                            st.markdown(f"- {row}")

    with p_col:
        st.subheader("PYQ analyzer")
        pyq_doc = _doc_picker("Question paper PDF", key="study_pyq_doc", allow_none=True)
        pyq_text = st.text_area(
            "Past year questions (optional if PDF selected)",
            placeholder="Paste previous year questions to detect repeats…",
            height=150,
            key="study_pyq_text",
        )
        if st.button("Analyze PYQs", type="primary", key="study_pyq_btn"):
            if not pyq_doc and not pyq_text.strip():
                st.warning("Select a PDF or paste past year questions.")
            else:
                payload = {}
                if pyq_doc:
                    payload["document_id"] = pyq_doc
                if pyq_text.strip():
                    payload["questions_text"] = pyq_text.strip()
                with st.spinner("Analyzing past year questions…"):
                    ok, res, err = api_try("POST", "study/pyq-analyze", json=payload)
                if ok and isinstance(res, dict):
                    st.session_state["study_pyq_result"] = res
                else:
                    st.warning(err or "PYQ analyzer is not available.")

        pyq_res = st.session_state.get("study_pyq_result")
        if isinstance(pyq_res, dict):
            disclaimer = pyq_res.get("disclaimer") or (
                "Historical frequency highlights past patterns only and does not guarantee what will appear on future exams."
            )
            st.warning(disclaimer)
            repeated = pyq_res.get("repeated_questions") or pyq_res.get("questions") or pyq_res.get("patterns") or []
            if not repeated:
                st.caption("No repeated questions detected.")
            for q in repeated:
                with st.container(border=True):
                    if isinstance(q, dict):
                        text = q.get("question") or q.get("topic") or q.get("text") or "Question"
                        freq = q.get("frequency", q.get("count", 1))
                        years = q.get("years") or []
                        st.markdown(f"**{text}**")
                        meta = f"Frequency: {freq}×"
                        if years:
                            meta += f" · Years: {', '.join(str(y) for y in years)}"
                        st.caption(meta)
                    else:
                        st.markdown(f"**{q}**")

with tab_exams:
    st.subheader("Mock exams & viva practice")
    exam_doc = _doc_picker("Source PDF", key="study_exam_doc")
    ec1, ec2, ec3 = st.columns(3)
    exam_type = ec1.selectbox(
        "Exam format",
        ["mixed", "mcq", "short", "descriptive", "viva"],
        key="study_exam_type",
    )
    num_q = ec2.number_input("Questions", min_value=1, max_value=25, value=5, key="study_exam_count")
    difficulty = ec3.selectbox("Difficulty", ["easy", "medium", "hard"], index=1, key="study_exam_diff")
    exam_topic = st.text_input("Topic focus (optional)", key="study_exam_topic")

    if st.button("Generate mock exam", type="primary", disabled=not exam_doc, key="study_exam_gen_btn"):
        payload = {
            "document_id": exam_doc,
            "exam_type": exam_type,
            "num_questions": int(num_q),
            "difficulty": difficulty,
        }
        if exam_topic.strip():
            payload["topic"] = exam_topic.strip()
        with st.spinner("Creating mock exam…"):
            ok, res, err = api_try("POST", "study/exams/generate", json=payload)
        if ok and isinstance(res, dict):
            st.session_state["study_active_exam"] = res
            st.session_state.pop("study_exam_result", None)
        else:
            st.warning(err or "Mock exam generator is not available.")

    active_exam = st.session_state.get("study_active_exam")
    if isinstance(active_exam, dict) and active_exam.get("questions"):
        st.divider()
        exam_id = str(active_exam.get("id") or active_exam.get("exam_id") or "")
        st.markdown(f"**{active_exam.get('title') or 'Active mock exam'}**")
        answers: dict[str, str] = {}
        for idx, q in enumerate(active_exam["questions"], start=1):
            qid = str(q.get("id") or f"q{idx}")
            qtype = str(q.get("type") or "short").lower()
            prompt = str(q.get("question") or q.get("prompt") or f"Question {idx}")
            marks_label = f" ({q['marks']} marks)" if q.get("marks") else ""
            st.markdown(f"**Q{idx}.** {prompt}{marks_label}")
            options = q.get("options") or []
            if qtype == "mcq" and options:
                answers[qid] = str(
                    st.radio(
                        f"Answer for Q{idx}",
                        options,
                        key=f"exam_ans_{exam_id}_{qid}",
                        label_visibility="collapsed",
                    )
                )
            else:
                answers[qid] = st.text_area(
                    f"Answer for Q{idx}",
                    placeholder="Type your response…",
                    key=f"exam_ans_{exam_id}_{qid}",
                    label_visibility="collapsed",
                    height=90,
                )

        if st.button("Submit exam", type="primary", key="study_exam_submit_btn"):
            submit_payload = {"exam_id": exam_id, "answers": answers}
            with st.spinner("Grading your answers…"):
                ok, res, err = api_try("POST", "study/exams/submit", json=submit_payload)
            if ok and isinstance(res, dict):
                st.session_state["study_exam_result"] = res
            else:
                st.warning(err or "Could not submit exam.")

    exam_result = st.session_state.get("study_exam_result")
    if isinstance(exam_result, dict):
        st.divider()
        st.subheader("Score breakdown")
        score = exam_result.get("score", exam_result.get("obtained_marks", 0))
        total = exam_result.get("total_marks", exam_result.get("max_score", 0))
        pct = exam_result.get("percentage")
        r1, r2 = st.columns(2)
        r1.metric("Score", f"{score} / {total}" if total else str(score))
        r2.metric("Percentage", f"{float(pct):.0f}%" if pct is not None else "—")
        for item in exam_result.get("breakdown") or exam_result.get("results") or []:
            with st.container(border=True):
                qlabel = item.get("question") or item.get("id") or "Question"
                awarded = item.get("score", item.get("marks_awarded"))
                max_m = item.get("max_marks", item.get("marks"))
                st.markdown(f"**{qlabel}**" + (f" — {awarded}/{max_m}" if awarded is not None and max_m is not None else ""))
                if item.get("feedback"):
                    st.caption(str(item["feedback"]))

    st.subheader("Attempt history")
    attempts = _items(api_optional("GET", "study/exams/attempts", default=[]))
    if not attempts:
        st.caption("No past exam attempts yet.")
    for att in attempts:
        with st.container(border=True):
            title = att.get("title") or att.get("exam_type") or "Mock exam"
            pct = att.get("percentage", att.get("score"))
            when = str(att.get("submitted_at") or att.get("created_at") or "")[:10]
            st.markdown(f"**{title}** — {pct}%" if pct is not None else f"**{title}**")
            if when:
                st.caption(when)

with tab_cards:
    fc_col, pl_col = st.columns(2)

    with fc_col:
        st.subheader("SM-2 Flashcards")
        fc_doc = _doc_picker("Source PDF", key="study_fc_doc")
        fc_topic = st.text_input("Topic (optional)", key="study_fc_topic")
        fc_count = st.number_input("Number of cards", min_value=1, max_value=30, value=5, key="study_fc_count")
        if st.button("Generate flashcards", type="primary", disabled=not fc_doc, key="study_fc_gen_btn"):
            payload = {"document_id": fc_doc, "count": int(fc_count)}
            if fc_topic.strip():
                payload["topic"] = fc_topic.strip()
            with st.spinner("Creating flashcards…"):
                ok, _, err = api_try("POST", "study/flashcards/generate", json=payload)
            if ok:
                st.success("Flashcards generated.")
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
                    st.caption("Rate recall quality (1 = forgot, 5 = easy)")
                    r_cols = st.columns(5)
                    for rating in range(1, 6):
                        if r_cols[rating - 1].button(str(rating), key=f"fc_rate_{cid}_{rating}", use_container_width=True):
                            ok, _, err = api_try(
                                "POST",
                                f"study/flashcards/{cid}/review",
                                json={"rating": rating},
                            )
                            if ok:
                                st.session_state.pop(show_key, None)
                                st.rerun()
                            else:
                                st.warning(err or "Could not save review.")

    with pl_col:
        st.subheader("Study planner")
        with st.expander("Create study plan", expanded=True):
            plan_title = st.text_input("Plan title", placeholder="e.g., Midterm prep", key="study_plan_title")
            exam_date = st.date_input("Exam date", value=date.today() + timedelta(days=14), key="study_plan_date")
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
                            "daily_goal_minutes": 45,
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

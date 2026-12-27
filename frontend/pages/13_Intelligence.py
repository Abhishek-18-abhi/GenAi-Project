"""Phase 8 Advanced RAG & Multi-Format Intelligence Hub."""

import streamlit as st
from utils.api_client import api_optional, api_try, invalidate_library
from utils.citations import citation, position

SUPPORTED_FORMATS = ["docx", "pptx", "txt", "md", "csv", "xlsx", "png", "jpg"]
UPLOAD_TYPES = [*SUPPORTED_FORMATS, "jpeg"]


def _items(payload, keys=("items", "results", "documents", "prompts")) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


def _extract_text(payload: dict, keys=("summary", "content", "markdown", "text", "result")) -> str:
    for key in keys:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def _fmt_ms(val) -> str:
    if isinstance(val, (int, float)):
        return f"{val:.0f} ms"
    return "—"


def _fmt_pct(val) -> str:
    if isinstance(val, (int, float)):
        pct = val * 100 if 0 <= val <= 1 else val
        return f"{pct:.1f}%"
    return "—"


st.title("Intelligence")
st.caption(
    "Multi-format import, entities and equations, cross-document comparison, version diffs, and retrieval evaluation."
)

raw_docs = api_optional("GET", "documents", default=[])
docs = [
    d for d in _items(raw_docs, ("items", "documents")) if isinstance(d, dict) and d.get("status") == "ready" and d.get("id")
]
doc_labels = {str(d["id"]): str(d.get("filename") or d["id"]) for d in docs}


def _require_docs(min_count: int = 1) -> bool:
    if len(doc_labels) < min_count:
        st.info(
            f"Upload at least {min_count} ready document(s) in the Library to use this tool."
        )
        st.page_link("pages/2_Dashboard.py", label="Go to Library")
        return False
    return True


tab_import, tab_entities, tab_compare, tab_diff, tab_eval = st.tabs(
    [
        "Import Formats",
        "Entities & Equations",
        "Compare & Conflicts",
        "Version Diff",
        "Evaluation",
    ]
)

with tab_import:
    st.subheader("Supported formats")
    st.markdown(
        " ".join(f"`{ext.upper()}`" for ext in SUPPORTED_FORMATS)
        + "  ·  PDFs remain available in the Library."
    )

    col_file, col_url = st.columns(2)
    with col_file:
        st.markdown("**Upload a document or image**")
        uploaded = st.file_uploader(
            "Choose a supported file",
            type=UPLOAD_TYPES,
            key="intel_import_file",
        )
        ocr_language = "eng"
        if uploaded is not None and uploaded.name.lower().endswith((".png", ".jpg", ".jpeg")):
            formats = api_optional("GET", "intelligence/formats", default={})
            languages = formats.get("ocr_languages", []) or ["eng"]
            ocr_language = st.selectbox("OCR language", languages, key="intel_ocr")
        if st.button(
            "Import file",
            type="primary",
            disabled=uploaded is None,
            key="intel_import_file_btn",
        ):
            if uploaded is not None:
                with st.spinner(f"Importing {uploaded.name}…"):
                    ok, res, err = api_try(
                        "POST",
                        "intelligence/import-format",
                        data={"ocr_language": ocr_language},
                        files={
                            "file": (
                                uploaded.name,
                                uploaded.getvalue(),
                                uploaded.type or "application/octet-stream",
                            )
                        },
                    )
                if ok and isinstance(res, dict):
                    invalidate_library()
                    st.session_state["intel_import_result"] = res
                    if not res.get("duplicate"):
                        st.success(f"Imported **{res.get('filename') or uploaded.name}**.")
                else:
                    st.warning(err or "Multi-format import is not available yet.")

    with col_url:
        st.markdown("**Import from an HTTPS URL**")
        import_url = st.text_input(
            "HTTPS URL",
            placeholder="https://example.org/research-notes",
            key="intel_import_url",
        )
        if st.button("Import URL", type="primary", key="intel_import_url_btn"):
            cleaned = import_url.strip()
            if not cleaned.startswith("https://"):
                st.warning("Enter a valid URL starting with https://.")
            else:
                with st.spinner("Fetching and indexing URL…"):
                    ok, res, err = api_try(
                        "POST",
                        "intelligence/import-url",
                        json={"url": cleaned},
                    )
                if ok and isinstance(res, dict):
                    invalidate_library()
                    st.session_state["intel_import_result"] = res
                    if not res.get("duplicate"):
                        st.success(f"Imported **{res.get('title') or res.get('filename') or cleaned}**.")
                else:
                    st.warning(err or "URL import is not available yet.")

    last_import = st.session_state.get("intel_import_result")
    if isinstance(last_import, dict):
        with st.container(border=True):
            st.markdown("**Latest import**")
            if last_import.get("duplicate"):
                st.info("Already in your library. This import used no additional quota.")
            meta_parts = []
            for key in ("filename", "title", "source_format", "format", "status", "page_count", "chunks"):
                if last_import.get(key) is not None:
                    meta_parts.append(f"{key.replace('_', ' ').title()}: {last_import[key]}")
            if meta_parts:
                st.caption(" · ".join(meta_parts))
            preview = _extract_text(last_import, ("preview", "excerpt", "text", "content"))
            if preview:
                st.text(preview[:600])

    st.info(
        "Audio transcription (MP3, WAV, M4A) is not enabled in this deployment. "
        "Audio files require a dedicated speech-to-text pipeline and are not processed automatically."
    )

with tab_entities:
    st.subheader("Entities, equations & suggested prompts")
    if _require_docs(1):
        ent_doc = st.selectbox(
            "Source document",
            list(doc_labels),
            format_func=doc_labels.get,
            key="intel_ent_doc",
        )
        if st.button("Extract entities & equations", type="primary", key="intel_ent_btn"):
            with st.spinner("Extracting entities and equations…"):
                ok, res, err = api_try(
                    "POST",
                    "intelligence/entities",
                    json={"document_id": ent_doc},
                )
            if ok and isinstance(res, dict):
                st.session_state["intel_entities_result"] = (ent_doc, res)
            else:
                st.warning(err or "Entity and equation extraction is not available yet.")

        cached_ent = st.session_state.get("intel_entities_result")
        if cached_ent and cached_ent[0] == ent_doc and isinstance(cached_ent[1], dict):
            data = cached_ent[1]
            fmt = data.get("source_format")
            if data.get("truncated"):
                st.warning("Extraction reached its limit. Some fields may be missing.")
            if data.get("fields"):
                st.markdown("**Extracted fields**")
                st.dataframe(
                    [{"Field": f["field"], "Value": f["value"], "Source": position(f, fmt)}
                     for f in data["fields"]],
                    hide_index=True, alt="Extracted values and their locations in the source",
                )
            left, right = st.columns(2)
            with left:
                st.markdown("**Extracted entities**")
                groups = {
                    group: data[group] for group in ("dates", "figures", "emails", "codes", "definitions")
                    if data.get(group)
                }
                entities = data.get("entities")
                if groups or isinstance(entities, list):
                    if isinstance(entities, dict):
                        groups.update(entities)
                    elif entities:
                        groups["entities"] = entities
                    entities = groups
                if isinstance(entities, dict) and entities:
                    for group, values in entities.items():
                        st.badge(str(group).replace("_", " ").title(), color="blue")
                        if isinstance(values, list):
                            for val in values:
                                if isinstance(val, dict):
                                    label = val.get("name") or val.get("text") or val.get("value") or str(val)
                                    if val.get("term") and val.get("definition"):
                                        label = f"{val['term']} — {val['definition']}"
                                    if category := val.get("type") or val.get("category"):
                                        label = f"{label} ({category})"
                                    if val.get("page_number"):
                                        label = f"{label} · {position(val, fmt)}"
                                    count = val.get("count")
                                    st.markdown(f"- {label}" + (f" ({count})" if count is not None else ""))
                                else:
                                    st.markdown(f"- {val}")
                        else:
                            st.markdown(f"- {values}")
                else:
                    st.caption("No entities extracted.")

            with right:
                st.markdown("**Equations & formulas**")
                equations = data.get("equations") or data.get("formulas") or []
                if not equations:
                    st.caption("No equations detected.")
                for eq in equations:
                    with st.container(border=True):
                        if isinstance(eq, dict):
                            expr = str(eq.get("expression") or eq.get("latex") or eq.get("equation") or eq.get("formula") or eq.get("text") or "")
                            if expr:
                                st.latex(expr) if "\\" in expr or "=" in expr else st.markdown(expr)
                            meta = []
                            page = eq.get("page_number", eq.get("page"))
                            if page is not None:
                                meta.append(position(eq, fmt))
                            if eq.get("context"):
                                meta.append(str(eq["context"]))
                            if meta:
                                st.caption(" · ".join(meta))
                        else:
                            expr = str(eq)
                            st.latex(expr) if "\\" in expr or "=" in expr else st.markdown(expr)

        st.divider()
        st.markdown("**Suggested prompts**")
        prompts_payload = api_optional("GET", f"intelligence/prompts/{ent_doc}", default=None)
        prompts = _items(prompts_payload, ("prompts", "items", "questions", "suggestions"))
        if not prompts:
            st.caption("No suggested prompts available for this document yet.")
        for prompt in prompts:
            text = prompt.get("prompt") or prompt.get("text") or prompt.get("question") if isinstance(prompt, dict) else str(prompt)
            if text:
                with st.container(border=True):
                    st.markdown(str(text))

with tab_compare:
    st.subheader("Compare documents & detect conflicts")
    if _require_docs(2):
        selected_docs = st.multiselect(
            "Select 2 to 5 documents",
            list(doc_labels),
            default=list(doc_labels)[: min(2, len(doc_labels))],
            max_selections=5,
            format_func=doc_labels.get,
            key="intel_cmp_docs",
        )
        focus_topic = st.text_input(
            "Focus topic (optional)",
            placeholder="e.g., pricing, methodology, conclusions",
            key="intel_cmp_topic",
        )
        enough = 2 <= len(selected_docs) <= 5
        if not enough:
            st.info("Choose between 2 and 5 documents to run multi-document analysis.")

        def _cmp_payload() -> dict:
            body: dict = {"document_ids": selected_docs}
            if focus_topic.strip():
                body["topic"] = focus_topic.strip()
            return body

        b1, b2, b3 = st.columns(3)
        if b1.button("Compare matrix", type="primary", disabled=not enough, key="intel_matrix_btn"):
            with st.spinner("Building comparison matrix…"):
                ok, res, err = api_try("POST", "intelligence/compare-matrix", json=_cmp_payload())
            if ok and isinstance(res, dict):
                st.session_state["intel_matrix_result"] = res
            else:
                st.warning(err or "Comparison matrix endpoint is not available yet.")

        if b2.button("Detect conflicts", disabled=not enough, key="intel_conflicts_btn"):
            with st.spinner("Scanning for conflicting claims…"):
                ok, res, err = api_try("POST", "intelligence/conflicts", json=_cmp_payload())
            if ok and isinstance(res, dict):
                st.session_state["intel_conflicts_result"] = res
            else:
                st.warning(err or "Conflict detection endpoint is not available yet.")

        if b3.button("Cross-summary", disabled=not enough, key="intel_cross_btn"):
            with st.spinner("Synthesizing cross-document summary…"):
                ok, res, err = api_try("POST", "intelligence/cross-summary", json=_cmp_payload())
            if ok and isinstance(res, dict):
                st.session_state["intel_cross_result"] = res
            else:
                st.warning(err or "Cross-document summary endpoint is not available yet.")

        matrix_res = st.session_state.get("intel_matrix_result")
        if isinstance(matrix_res, dict):
            st.markdown("**Comparison matrix**")
            rows = matrix_res.get("rows") or matrix_res.get("matrix") or matrix_res.get("items") or []
            if matrix_res.get("fields"):
                rows = []
                for field in matrix_res["fields"]:
                    row = {"Field": field["field"], "Status": field["status"]}
                    for index, value in enumerate(field["values"], 1):
                        row[f"{index}. {value['filename']}"] = (
                            f"{value['value']} · {position(value)}" if value.get("present") else "—"
                        )
                    rows.append(row)
            if isinstance(rows, list) and rows:
                st.dataframe(rows, width="stretch", alt="Field values and locations across the selected documents")
            elif _extract_text(matrix_res):
                st.markdown(_extract_text(matrix_res))
            else:
                st.caption("No matrix rows returned.")

        conflicts_res = st.session_state.get("intel_conflicts_result")
        if isinstance(conflicts_res, dict):
            st.markdown("**Detected conflicts**")
            conflicts = _items(conflicts_res, ("conflicts", "items", "results"))
            if not conflicts:
                st.success("No direct conflicts detected across the selected documents.")
            for item in conflicts:
                with st.container(border=True):
                    if isinstance(item, dict):
                        topic = item.get("field") or item.get("topic") or item.get("aspect") or item.get("claim") or "Conflict"
                        severity = str(item.get("severity") or "").lower()
                        color = {"high": "red", "medium": "orange", "low": "blue"}.get(severity, "gray")
                        st.markdown(f"**{topic}**")
                        if severity:
                            st.badge(severity.title(), color=color)
                        detail = item.get("explanation") or item.get("summary") or item.get("description") or ""
                        if detail:
                            st.caption(str(detail))
                        positions = item.get("values") or item.get("positions") or item.get("claims") or item.get("evidence") or []
                        for pos in positions:
                            if isinstance(pos, dict):
                                src = pos.get("document") or pos.get("filename") or pos.get("document_id") or "Document"
                                claim = pos.get("statement") or pos.get("claim") or pos.get("value") or str(pos)
                                st.text(f"{src} · {position(pos)} · {claim}")
                            else:
                                st.markdown(f"- {pos}")
                    else:
                        st.markdown(f"- {item}")

            for agreement in conflicts_res.get("agreements", []):
                st.text(f"Agreement · {agreement['field']} · {agreement['value']}")
                if agreement.get("citations"):
                    st.caption(" · ".join(map(citation, agreement["citations"])))

        cross_res = st.session_state.get("intel_cross_result")
        if isinstance(cross_res, dict):
            st.markdown("**Cross-document summary**")
            for point in cross_res.get("summary_points", []):
                st.text(point["text"])
                st.caption(" · ".join(citation(c) for c in point.get("citations", [])))
            text = _extract_text(cross_res)
            if text:
                st.markdown(text)
            for label, key in [("Shared themes", "agreements"), ("Key differences", "differences")]:
                entries = cross_res.get(key) or []
                if isinstance(entries, list) and entries:
                    st.markdown(f"*{label}*")
                    for entry in entries:
                        st.markdown(f"- {entry}")

with tab_diff:
    st.subheader("Document version diff")
    if _require_docs(2):
        doc_keys = list(doc_labels)
        d_left, d_right = st.columns(2)
        left_id = d_left.selectbox(
            "Left document (baseline)",
            doc_keys,
            index=0,
            format_func=doc_labels.get,
            key="intel_diff_left",
        )
        right_id = d_right.selectbox(
            "Right document (updated)",
            doc_keys,
            index=1 if len(doc_keys) > 1 else 0,
            format_func=doc_labels.get,
            key="intel_diff_right",
        )
        same_doc = left_id == right_id
        if same_doc:
            st.warning("Select two different documents to compare versions.")
        if st.button("Compare versions", type="primary", disabled=same_doc, key="intel_diff_btn"):
            with st.spinner("Computing version diff…"):
                ok, res, err = api_try(
                    "POST",
                    "intelligence/version-diff",
                    json={"left_id": left_id, "right_id": right_id},
                )
            if ok and isinstance(res, dict):
                st.session_state["intel_diff_result"] = res
            else:
                st.warning(err or "Version diff endpoint is not available yet.")

        diff_res = st.session_state.get("intel_diff_result")
        if isinstance(diff_res, dict):
            stats = diff_res.get("stats") if isinstance(diff_res.get("stats"), dict) else {}
            added = diff_res.get("added", stats.get("added", 0))
            removed = diff_res.get("removed", stats.get("removed", 0))
            changed = diff_res.get("changed", diff_res.get("modified", stats.get("changed", stats.get("modified", 0))))
            m1, m2, m3 = st.columns(3)
            m1.metric("Added", len(added) if isinstance(added, list) else int(added or 0))
            m2.metric("Removed", len(removed) if isinstance(removed, list) else int(removed or 0))
            m3.metric("Changed", len(changed) if isinstance(changed, list) else int(changed or 0))

            summary = _extract_text(diff_res)
            if summary:
                st.markdown(summary)

            changes = _items(diff_res, ("changes", "diffs", "items", "sections"))
            if changes:
                st.dataframe(changes, width="stretch", alt="Changes between document versions")
            elif isinstance(added, list) or isinstance(removed, list) or isinstance(changed, list):
                for label, color, entries in [
                    ("Added", "green", added if isinstance(added, list) else []),
                    ("Removed", "red", removed if isinstance(removed, list) else []),
                    ("Changed", "orange", changed if isinstance(changed, list) else []),
                ]:
                    if entries:
                        st.badge(label, color=color)
                        for entry in entries:
                            if isinstance(entry, dict) and "line" in entry:
                                side = "left" if label == "Removed" else "right"
                                fmt = diff_res.get(side, {}).get("source_format")
                                st.text(f"{position(entry, fmt)} · {entry['line']}")
                            else:
                                st.text(str(entry))

with tab_eval:
    st.subheader("Retrieval & RAG evaluation")
    eval_data = api_optional("GET", "intelligence/evaluation", default=None)
    if not isinstance(eval_data, dict):
        st.info(
            "Evaluation metrics are not available yet. Once the Intelligence API is active, "
            "historical benchmarks, feedback counts, latency, and cache stats will appear here."
        )
    else:
        latency = eval_data.get("latency_ms") or eval_data.get("latency") or {}
        feedback = eval_data.get("live_feedback") or eval_data.get("feedback") or {}
        cache = eval_data.get("cache") if isinstance(eval_data.get("cache"), dict) else {}

        p50 = eval_data.get("latency_p50_ms", latency.get("p50_ms", latency.get("p50")))
        p95 = eval_data.get("latency_p95_ms", latency.get("p95_ms", latency.get("p95")))
        pos = feedback.get("positive", feedback.get("up", eval_data.get("feedback_positive", 0)))
        neg = feedback.get("negative", feedback.get("down", eval_data.get("feedback_negative", 0)))
        hit_rate = cache.get("hit_rate", eval_data.get("cache_hit_rate"))

        st.markdown("**Your account**")
        e1, e2, e3, e4 = st.columns(4)
        e1.metric("Latency p50", _fmt_ms(p50))
        e2.metric("Latency p95", _fmt_ms(p95))
        e3.metric("Positive feedback", int(pos or 0))
        e4.metric("Negative feedback", int(neg or 0))
        resources = eval_data.get("resources")
        if resources:
            for col, key in zip(st.columns(4), ("documents", "pages", "chunks", "source_bytes")):
                col.metric(key.replace("_", " ").capitalize(), f"{resources[key]:,}")

        trend = eval_data.get("feedback_trend")
        if trend:
            st.markdown("**Feedback by message date · Last 7 days (UTC)**")
            st.dataframe(
                [{"Date": day["date"], "Helpful": day["up"], "Needs work": day["down"]}
                 for day in trend],
                hide_index=True, alt="Daily positive and negative feedback by message date",
            )

        if cache:
            st.markdown("**Server cache · Administrators**")
            st.metric("Cache hit rate", _fmt_pct(hit_rate))
            size = cache.get("size", cache.get("entries"))
            st.caption(
                f"Hits: {cache.get('hits', 0)} · Misses: {cache.get('misses', 0)}"
                + (f" · Entries: {size}" if size is not None else "")
            )

        st.markdown("**Historical benchmark snapshot**")
        if eval_data.get("comparison"):
            st.caption("Phase A and B used the same 48 historical questions.")
            st.dataframe(
                eval_data["comparison"], hide_index=True,
                column_config={"pipeline": "Pipeline", "hit_at_1": "Hit@1",
                               "citation_accuracy": "Citation accuracy",
                               "not_found_accuracy": "Not-found accuracy"},
                alt="Retrieval and citation quality on the 48-question historical benchmark",
            )
        if eval_data.get("model_note"):
            st.caption(eval_data["model_note"])
        benchmarks = _items(eval_data, ("benchmarks", "benchmark", "history", "historical_benchmarks", "metrics"))
        historical = eval_data.get("historical_benchmarks")
        if isinstance(historical, dict):
            benchmarks = [
                {"Set": group, "Metric": label.replace("_", " "), "Result": str(value)}
                for group, metrics in historical.items() if isinstance(metrics, dict)
                for label, value in metrics.items()
            ]
        if benchmarks:
            st.dataframe(benchmarks, width="stretch", alt="Recorded benchmark results by test set")
        elif not eval_data.get("comparison"):
            st.caption("No historical benchmark entries recorded.")

import streamlit as st
from utils.api_client import (
    api,
    api_optional,
    api_try,
    invalidate_library,
    library_documents,
    upload_pdf,
)

PAGE_SIZE = 20
VIEW_OPTIONS = ["All documents", "Favorites", "Recent", "Trash"]
SORT_OPTIONS = ["Newest", "Oldest", "Name", "Pages", "Recently opened"]


def retry_library():
    st.button("Retry loading library", on_click=invalidate_library)


def reset_visible():
    st.session_state.library_visible = PAGE_SIZE


def show_more():
    st.session_state.library_visible += PAGE_SIZE


def _as_list(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return payload.get("items") or []
    return []


def _is_trashed(doc: dict) -> bool:
    return bool(doc.get("trashed_at") or doc.get("deleted_at") or doc.get("status") == "trashed")


def _sort_docs(items: list[dict], choice: str) -> list[dict]:
    if choice == "Oldest":
        return sorted(items, key=lambda d: d.get("created_at") or "")
    if choice == "Name":
        return sorted(items, key=lambda d: (d.get("filename") or "").lower())
    if choice == "Pages":
        return sorted(items, key=lambda d: int(d.get("page_count") or 0), reverse=True)
    if choice == "Recently opened":
        return sorted(
            items,
            key=lambda d: d.get("last_opened_at") or d.get("created_at") or "",
            reverse=True,
        )
    return sorted(items, key=lambda d: d.get("created_at") or "", reverse=True)


def _restore_document(doc_id: str) -> tuple[bool, str | None]:
    ok, _, err = api_try("POST", f"documents/{doc_id}/restore")
    if ok:
        return True, None
    ok, _, err2 = api_try("PATCH", f"documents/{doc_id}", json={"trashed": False})
    return ok, err2 or err


def _trash_document(doc_id: str) -> tuple[bool, str | None]:
    ok, _, err = api_try("PATCH", f"documents/{doc_id}", json={"trashed": True})
    if ok:
        return True, None
    ok, _, err2 = api_try("POST", f"documents/{doc_id}/trash")
    return ok, err2 or err


st.title("Document library")
for notice in st.session_state.pop("upload_notices", []):
    st.info(notice)

with st.spinner("Loading plan usage…"):
    plan = api("GET", "usage", on_error=retry_library)["usage"]

with st.expander("Upload a PDF"):
    st.caption(
        f"{plan['name']} plan · Up to {plan['max_mb']} MB and {plan['max_pages'] or 'unlimited'} pages per document"
    )
    uploaded = st.file_uploader(
        "Choose a PDF with text or an English scan",
        type=["pdf"],
        accept_multiple_files=True,
    )
    upload_list = (
        uploaded if isinstance(uploaded, list) else ([uploaded] if uploaded else [])
    )
    if st.button("Add to library", type="primary", disabled=not upload_list):
        notices: list[str] = []
        uploaded_any = False
        for file in upload_list:
            if file.size > plan["max_mb"] * 1024**2:
                st.error(f"{file.name} exceeds your plan's size limit.")
            else:
                result = upload_pdf(file.name, file.getvalue())
                uploaded_any = True
                if isinstance(result, dict) and result.get("duplicate_of"):
                    notices.append(
                        f"'{file.name}' matches an existing document (duplicate detected)."
                    )
        if notices:
            st.session_state["upload_notices"] = notices
        if uploaded_any:
            st.rerun()

cols = st.columns(3)
cols[0].metric(
    "Uploads this month", f"{plan['documents_processed']} / {plan['monthly_documents']}"
)
cols[1].metric("Pages indexed", plan["pages_processed"])
cols[2].metric("Questions asked", plan["questions_asked"])

view = st.segmented_control(
    "Library view",
    VIEW_OPTIONS,
    default="All documents",
    label_visibility="collapsed",
    key="library_view",
)
if not view:
    view = "All documents"

if view == "Trash":
    st.caption("Items stay in Trash until you restore or permanently delete them.")

folders = _as_list(api_optional("GET", "folders?kind=document", default=[]))
folder_names = {str(f["id"]): f.get("name", "Untitled") for f in folders if f.get("id")}

search_col, folder_col, sort_col, new_folder_col = st.columns(
    [3, 1.5, 1.5, 1], vertical_alignment="bottom"
)
with search_col:
    query = st.text_input(
        "Search library",
        placeholder="Search by filename or tag",
        label_visibility="collapsed",
        on_change=reset_visible,
    )
with folder_col:
    folder_options = {"": "All folders", **folder_names}
    selected_folder = st.selectbox(
        "Folder",
        list(folder_options),
        format_func=folder_options.get,
        label_visibility="collapsed",
        key="library_folder_filter",
        on_change=reset_visible,
    )
with sort_col:
    sort_choice = st.selectbox(
        "Sort",
        SORT_OPTIONS,
        index=0,
        label_visibility="collapsed",
        key="library_sort",
    )
with new_folder_col:
    with st.popover("New folder"):
        folder_name = st.text_input(
            "Folder name", max_chars=60, key="new_folder_name"
        ).strip()
        if st.button("Create folder", disabled=not folder_name, key="create_folder_btn"):
            ok, _, err = api_try(
                "POST", "folders", json={"name": folder_name, "kind": "document"}
            )
            if ok:
                st.rerun()
            else:
                st.error(err or "Could not create folder.")

if view == "Trash":
    docs = _as_list(api_optional("GET", "documents?trashed=true", default=[]))
    matches = [d for d in docs if _is_trashed(d) or d.get("trashed", True)]
else:
    docs = library_documents(retry_library)
    matches = [d for d in docs if not _is_trashed(d)]
    if view == "Favorites":
        matches = [d for d in matches if d.get("is_favorite")]
    elif view == "Recent":
        recent = [d for d in matches if d.get("last_opened_at")]
        matches = recent if recent else matches

if selected_folder:
    matches = [d for d in matches if str(d.get("folder_id") or "") == selected_folder]

if query:
    needle = query.lower()
    matches = [
        d
        for d in matches
        if needle in (d.get("filename") or "").lower()
        or needle in (d.get("category") or "").lower()
        or any(needle in str(t).lower() for t in (d.get("tags") or []))
    ]

if view == "Recent" and sort_choice == "Newest":
    matches = _sort_docs(matches, "Recently opened")
else:
    matches = _sort_docs(matches, sort_choice)

if not matches:
    if query:
        st.info("No matches.")
    elif view == "Favorites":
        st.info("No favorites yet. Star documents from the More menu.")
    elif view == "Trash":
        st.info("Trash is empty.")
    elif view == "Recent":
        st.info("Open a document to see it here.")
    else:
        st.info("Upload your first PDF to start reading.")

if view != "Trash" and any(d["status"] in ("pending", "processing") for d in docs):
    st.button("Refresh status", on_click=invalidate_library)

if matches:
    with st.expander("Bulk actions"):
        doc_labels = {str(d["id"]): d["filename"] for d in matches}
        selected_ids = st.multiselect(
            "Select documents",
            list(doc_labels),
            format_func=doc_labels.get,
            key="bulk_selected_docs",
        )
        if view == "Trash":
            b1, b2 = st.columns(2)
            if b1.button(
                "Restore selected", disabled=not selected_ids, key="bulk_restore"
            ):
                for sid in selected_ids:
                    _restore_document(sid)
                invalidate_library()
                st.rerun()
            bulk_confirm = b2.checkbox(
                "Confirm permanent delete", key="bulk_delete_confirm"
            )
            if b2.button(
                "Delete selected permanently",
                disabled=not (selected_ids and bulk_confirm),
                key="bulk_delete",
            ):
                for sid in selected_ids:
                    api_try("DELETE", f"documents/{sid}?permanent=true")
                invalidate_library()
                st.rerun()
        else:
            b1, b2, b3 = st.columns(3)
            if b1.button(
                "Favorite selected", disabled=not selected_ids, key="bulk_fav"
            ):
                for sid in selected_ids:
                    api_try("PATCH", f"documents/{sid}", json={"is_favorite": True})
                invalidate_library()
                st.rerun()
            if b2.button(
                "Unfavorite selected", disabled=not selected_ids, key="bulk_unfav"
            ):
                for sid in selected_ids:
                    api_try("PATCH", f"documents/{sid}", json={"is_favorite": False})
                invalidate_library()
                st.rerun()
            if b3.button(
                "Move selected to Trash", disabled=not selected_ids, key="bulk_trash"
            ):
                for sid in selected_ids:
                    _trash_document(sid)
                invalidate_library()
                st.rerun()

visible = st.session_state.setdefault("library_visible", PAGE_SIZE)
for d in matches[:visible]:
    key = str(d["id"])
    is_fav = bool(d.get("is_favorite"))
    tags = d.get("tags") or []
    category = d.get("category")
    doc_folder = folder_names.get(str(d.get("folder_id") or ""))
    with st.container(border=True):
        a, b, c, e = st.columns([4, 1, 1, 1], vertical_alignment="center")
        a.text(d["filename"])
        meta = [f"{d.get('page_count', 0)} pages", (d.get("created_at") or "")[:10]]
        if is_fav:
            meta.insert(0, "★ Favorite")
        if doc_folder:
            meta.append(f"Folder: {doc_folder}")
        if tags:
            meta.append("Tags: " + ", ".join(str(t) for t in tags))
        a.caption("  ·  ".join(part for part in meta if part))
        if category:
            b.badge(str(category), color="violet")
        else:
            b.badge(
                d["status"].title(),
                color={"failed": "red", "ready": "green", "trashed": "orange"}.get(
                    d["status"], "blue"
                ),
            )
        if view == "Trash":
            if c.button("Restore", key="restore" + key):
                ok, err = _restore_document(key)
                if ok:
                    invalidate_library()
                    st.rerun()
                else:
                    st.error(err or "Could not restore document.")
            with e.popover("More"):
                confirm = st.checkbox("Delete PDF and its chats", key="ask" + key)
                if st.button(
                    "Delete permanently", disabled=not confirm, key="del" + key
                ):
                    api("DELETE", "documents/" + key)
                    st.rerun()
        else:
            if d.get("needs_index"):
                if c.button("Index for chat", key="reindex" + key):
                    ok, _, err = api_try("POST", f"intelligence/reindex/{key}")
                    if ok:
                        invalidate_library()
                        st.rerun()
                    else:
                        st.error(err or "Indexing failed. Try again.")
            elif c.button("Chat", key="chat" + key, disabled=d["status"] != "ready"):
                st.session_state.focus = key
                st.switch_page("pages/4_Chat.py")
            with e.popover("More"):
                if st.button(
                    "Summarize", key="sum" + key, disabled=d["status"] != "ready"
                ):
                    st.session_state.focus = key
                    st.switch_page("pages/5_Summaries.py")
                if st.button(
                    "Remove favorite" if is_fav else "Add to favorites",
                    key="fav" + key,
                ):
                    ok, _, err = api_try(
                        "PATCH", "documents/" + key, json={"is_favorite": not is_fav}
                    )
                    if ok:
                        st.rerun()
                    else:
                        st.error(err or "Could not update favorite.")
                name = st.text_input("Filename", d["filename"], key="name" + key)
                if st.button("Rename", key="save" + key):
                    api("PATCH", "documents/" + key, json={"filename": name})
                    st.rerun()
                if folder_names:
                    assign_options = {"": "No folder", **folder_names}
                    current_folder = str(d.get("folder_id") or "")
                    if current_folder not in assign_options:
                        current_folder = ""
                    target_folder = st.selectbox(
                        "Folder",
                        list(assign_options),
                        index=list(assign_options).index(current_folder),
                        format_func=assign_options.get,
                        key="doc_folder_" + key,
                    )
                    if st.button("Move to folder", key="move_folder_" + key):
                        ok, _, err = api_try(
                            "PATCH",
                            "documents/" + key,
                            json={"folder_id": target_folder or None},
                        )
                        if ok:
                            st.rerun()
                        else:
                            st.error(err or "Could not move document.")
                tags_raw = st.text_input(
                    "Tags (comma-separated)",
                    ", ".join(str(t) for t in tags),
                    key="tags_" + key,
                )
                if st.button("Save tags", key="save_tags_" + key):
                    cleaned = [t.strip() for t in tags_raw.split(",") if t.strip()]
                    ok, _, err = api_try(
                        "PATCH", "documents/" + key, json={"tags": cleaned}
                    )
                    if ok:
                        st.rerun()
                    else:
                        st.error(err or "Could not save tags.")
                if st.button("Move to Trash", key="trash_" + key):
                    ok, err = _trash_document(key)
                    if ok:
                        invalidate_library()
                        st.rerun()
                    else:
                        st.error(err or "Could not move document to Trash.")
                confirm = st.checkbox("Delete PDF and its chats", key="ask" + key)
                if st.button(
                    "Delete permanently", disabled=not confirm, key="del" + key
                ):
                    api("DELETE", "documents/" + key)
                    st.rerun()

            if d["status"] == "failed":
                st.error(d["error"])
            if d.get("managed"):
                if d["status"] in {"pending", "processing"} and d["page_count"]:
                    done = d["processed"]
                    st.progress(done / d["page_count"], text=f"{done} pages indexed")
                if d["status"] in {"failed", "pending", "processing"}:
                    action = "retry" if d["status"] == "failed" else "cancel"
                    if st.button(action.title(), key=action + key):
                        api("POST", f"documents/{key}/{action}")
                        st.rerun()
            if st.toggle("Notes & bookmarks", key="notes_open_" + key):
                notes = _as_list(
                    api_optional(
                        "GET", f"annotations?document_id={key}", default=[]
                    )
                )
                if not notes:
                    st.caption("No notes or bookmarks for this document yet.")
                for note in notes:
                    nid = str(note.get("id", ""))
                    nc1, nc2 = st.columns([5, 1], vertical_alignment="center")
                    kind_label = (note.get("kind") or "note").title()
                    page_num = note.get("page") or note.get("page_number") or 1
                    body = note.get("note") or note.get("content") or ""
                    nc1.caption(
                        f"**{kind_label} · p. {page_num}**"
                        + (f" — {body}" if body else "")
                    )
                    if nid and nc2.button("Delete", key="del_note_" + nid):
                        ok, _, err = api_try("DELETE", f"annotations/{nid}")
                        if ok:
                            st.rerun()
                        else:
                            st.error(err or "Could not delete annotation.")
                max_page = max(1, int(d.get("page_count") or 1))
                ac1, ac2, ac3, ac4 = st.columns([1, 1.2, 3, 1.2], vertical_alignment="bottom")
                ann_page = ac1.number_input(
                    "Page", min_value=1, max_value=max_page, value=1, key="ann_p_" + key
                )
                ann_kind = ac2.selectbox(
                    "Type", ["note", "bookmark"], key="ann_k_" + key
                )
                ann_text = ac3.text_input(
                    "Note", max_chars=500, key="ann_t_" + key
                ).strip()
                if ac4.button("Save note", key="ann_save_" + key):
                    ok, _, err = api_try(
                        "POST",
                        "annotations",
                        json={
                            "document_id": key,
                            "page": int(ann_page),
                            "kind": ann_kind,
                            "note": ann_text,
                        },
                    )
                    if ok:
                        st.rerun()
                    else:
                        st.error(err or "Could not save note.")

if visible < len(matches):
    st.button("Show more documents", on_click=show_more)

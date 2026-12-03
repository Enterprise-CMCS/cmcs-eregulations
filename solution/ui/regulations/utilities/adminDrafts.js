const EXCLUDED_FIELDS = new Set([
    "csrfmiddlewaretoken",
    "_admin_draft_id",
    "_admin_draft_revision",
    "_admin_draft_conflict_hash",
    "_save",
    "_continue",
    "_addanother",
    "_saveasnew",
    "_resolve_draft_conflicts",
]);

const SAVE_DELAY_MS = 750;

function csrfToken(documentObject) {
    const cookie = documentObject.cookie
        .split(";")
        .map((item) => item.trim())
        .find((item) => item.startsWith("csrftoken="));
    return cookie ? decodeURIComponent(cookie.slice("csrftoken=".length)) : "";
}

function nextPath(windowObject) {
    return `${windowObject.location.pathname}${windowObject.location.search}`;
}

function addValue(target, name, value) {
    if (target[name] === undefined) {
        target[name] = value;
    } else if (Array.isArray(target[name])) {
        target[name].push(value);
    } else {
        target[name] = [target[name], value];
    }
}

function isExcludedField(name) {
    return EXCLUDED_FIELDS.has(name)
        || name.startsWith("_draft_conflict_choice_")
        || name.startsWith("_draft_save_conflict_choice_");
}

function clonePayload(payload) {
    return JSON.parse(JSON.stringify(payload));
}

function renderDraftConflictPanel(documentObject, conflicts, onApply) {
    const panel = documentObject.querySelector("#admin-draft-save-conflict-panel");
    if (!panel) return;

    panel.replaceChildren();
    panel.hidden = false;
    panel.className = "admin-draft-conflict-panel";
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-labelledby", "admin-draft-save-conflict-title");

    const heading = documentObject.createElement("h2");
    heading.id = "admin-draft-save-conflict-title";
    heading.textContent = "This draft was updated in another session";
    panel.append(heading);

    const description = documentObject.createElement("p");
    description.textContent = "Choose which value to keep for each overlapping change. Applying choices saves only the draft; the canonical object is unchanged until you click Admin Save.";
    panel.append(description);

    const table = documentObject.createElement("table");
    table.className = "admin-draft-conflict-table";
    const header = documentObject.createElement("thead");
    const headerRow = documentObject.createElement("tr");
    ["Field", "Previously saved", "Latest draft", "Your changes"].forEach((label) => {
        const cell = documentObject.createElement("th");
        cell.scope = "col";
        cell.textContent = label;
        headerRow.append(cell);
    });
    header.append(headerRow);
    table.append(header);

    const body = documentObject.createElement("tbody");
    const choiceGroups = [];
    conflicts.forEach((conflict, index) => {
        const row = documentObject.createElement("tr");
        const field = documentObject.createElement("th");
        field.scope = "row";
        field.textContent = conflict.display_path || conflict.path;
        row.append(field);

        ["base", "current", "draft"].forEach((key) => {
            const cell = documentObject.createElement("td");
            const value = documentObject.createElement("pre");
            value.textContent = conflict[`${key}_display`] ?? String(conflict[key] ?? "(empty)");
            cell.append(value);
            if (key !== "base") {
                const label = documentObject.createElement("label");
                label.className = "admin-draft-conflict-choice";
                const input = documentObject.createElement("input");
                input.type = "radio";
                input.name = `_draft_save_conflict_choice_${index}`;
                input.value = key === "current" ? "current" : "draft";
                input.dataset.adminDraftConflictControl = "true";
                label.append(input, documentObject.createTextNode(
                    key === "current" ? "Use latest saved value" : "Keep my value",
                ));
                cell.append(label);
            }
            row.append(cell);
        });
        body.append(row);
        choiceGroups.push({ index, path: conflict.path });
    });
    table.append(body);
    panel.append(table);

    const error = documentObject.createElement("p");
    error.className = "admin-draft-conflict-summary";
    error.setAttribute("role", "alert");
    error.hidden = true;
    panel.append(error);

    const applyButton = documentObject.createElement("button");
    applyButton.type = "button";
    applyButton.className = "button admin-draft-conflict-actions";
    applyButton.textContent = "Apply choices to draft";
    applyButton.dataset.adminDraftConflictControl = "true";
    applyButton.addEventListener("click", async () => {
        const choices = {};
        for (const group of choiceGroups) {
            const selected = panel.querySelector(`input[name="_draft_save_conflict_choice_${group.index}"]:checked`);
            if (!selected) {
                error.textContent = "Choose a value for every conflicting field.";
                error.hidden = false;
                return;
            }
            choices[group.path] = selected.value;
        }
        error.hidden = true;
        applyButton.disabled = true;
        try {
            await onApply(choices);
        } catch {
            error.textContent = "The resolution could not be saved. Your draft was not replaced; please try again.";
            error.hidden = false;
        } finally {
            applyButton.disabled = false;
        }
    });
    panel.append(applyButton);
}

function formPayload(form) {
    const fields = {};
    const manyToMany = {};
    const inlines = {};
    const inlinePrefixes = [...form.querySelectorAll("input[name$='-TOTAL_FORMS']")]
        .map((input) => input.name.slice(0, -"-TOTAL_FORMS".length));
    const multipleFields = new Set(
        [...form.querySelectorAll("select[multiple][name]")].map((select) => select.name),
    );

    const inlineMatch = (name) => {
        const prefix = inlinePrefixes.find((candidate) => name.startsWith(`${candidate}-`));
        if (!prefix) return null;
        const match = name.match(new RegExp(`^${prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}-(\\d+)-(.+)$`));
        return match ? { prefix, index: Number(match[1]), field: match[2] } : null;
    };

    for (const [name, rawValue] of new FormData(form).entries()) {
        if (isExcludedField(name) || name.endsWith("-TOTAL_FORMS") || name.endsWith("-INITIAL_FORMS")
            || name.endsWith("-MIN_NUM_FORMS") || name.endsWith("-MAX_NUM_FORMS")) continue;
        if (rawValue instanceof File) continue;

        const value = rawValue;
        const inline = inlineMatch(name);
        if (inline) {
            inlines[inline.prefix] ??= [];
            inlines[inline.prefix][inline.index] ??= {};
            addValue(inlines[inline.prefix][inline.index], inline.field, value);
        } else if (multipleFields.has(name)) {
            addValue(manyToMany, name, value);
        } else {
            addValue(fields, name, value);
        }
    }

    form.querySelectorAll("input[type='checkbox'][name]").forEach((input) => {
        if (!isExcludedField(input.name) && !inlineMatch(input.name)) {
            fields[input.name] = input.checked;
        }
    });

    return {
        fields,
        ...(Object.keys(manyToMany).length ? { many_to_many: manyToMany } : {}),
        ...(Object.keys(inlines).length ? { inlines } : {}),
    };
}

export function createAdminDraftTracker({ documentObject = document, windowObject = window, fetchFunction = fetch } = {}) {
    const state = documentObject.querySelector("#admin-draft-state");
    const form = documentObject.querySelector("form[id$='_form']");
    if (!state || !form) return null;

    let dirty = false;
    let saving = null;
    let saveTimer = null;
    let attachmentUpload = null;
    let draftConflictPending = false;
    const previousConflictControlStates = new WeakMap();
    let lastSavedPayload = clonePayload(formPayload(form));
    const statusElement = documentObject.querySelector("#admin-draft-status");
    const discardButton = documentObject.querySelector("#admin-draft-discard");
    const persistenceEnabled = state.dataset.draftPersistenceEnabled !== "false";

    const setStatus = (status) => {
        state.dataset.draftStatus = status;
        if (statusElement) {
            statusElement.textContent = {
                "discard-failed": "Draft discard failed",
                disabled: "Draft saving disabled",
                "create-conflict": "A draft already exists; reload this page to continue.",
                "draft-conflict": "Draft conflicts need your attention",
                "save-failed": "Draft save failed",
                merged: "Draft changes merged; reloading the latest draft…",
                saved: "Draft saved",
                "not-saved": "Draft not saved",
                saving: "Saving draft…",
                unsaved: "Unsaved draft changes",
                uploading: "Saving draft attachment…",
            }[status] || status;
        }
    };

    setStatus(!persistenceEnabled ? "disabled" : state.dataset.draftPending === "true" ? "not-saved" : "saved");

    const setDraftRevision = (revision) => {
        state.dataset.draftRevision = String(revision);
        const revisionInput = form.querySelector("input[name='_admin_draft_revision']");
        if (revisionInput) revisionInput.value = String(revision);
    };

    const reloadDraftForm = (draftId, mergeStatus) => {
        const url = new URL(windowObject.location.href);
        url.searchParams.set("draft", draftId);
        url.searchParams.delete("conflict");
        url.searchParams.delete("view_current");
        if (mergeStatus) url.searchParams.set("draft_merge", mergeStatus);
        windowObject.location.assign(url.href);
    };

    const setDraftConflictPending = () => {
        if (draftConflictPending) return;
        draftConflictPending = true;
        dirty = false;
        windowObject.clearTimeout(saveTimer);
        const panel = documentObject.querySelector("#admin-draft-save-conflict-panel");
        form.querySelectorAll("input:not([type='hidden']), select, textarea, button").forEach((control) => {
            if (panel?.contains(control)) return;
            previousConflictControlStates.set(control, control.disabled);
            control.disabled = true;
        });
    };

    const clearDraftConflictPending = () => {
        draftConflictPending = false;
        form.querySelectorAll("input:not([type='hidden']), select, textarea, button").forEach((control) => {
            if (!previousConflictControlStates.has(control)) return;
            control.disabled = previousConflictControlStates.get(control);
            previousConflictControlStates.delete(control);
        });
    };

    const applyDraftResult = (result) => {
        state.dataset.draftId = result.id;
        setDraftRevision(result.draft_revision);
        state.dataset.draftSaveUrl = result.save_url;
        state.dataset.draftDiscardUrl = result.discard_url;
        state.dataset.draftAttachmentUrl = result.attachment_url;
        state.dataset.draftPending = "false";
        let draftIdInput = form.querySelector("input[name='_admin_draft_id']");
        if (!draftIdInput) {
            draftIdInput = documentObject.createElement("input");
            draftIdInput.type = "hidden";
            draftIdInput.name = "_admin_draft_id";
            form.append(draftIdInput);
        }
        draftIdInput.value = result.id;
        let revisionInput = form.querySelector("input[name='_admin_draft_revision']");
        if (!revisionInput) {
            revisionInput = documentObject.createElement("input");
            revisionInput.type = "hidden";
            revisionInput.name = "_admin_draft_revision";
            form.append(revisionInput);
        }
        revisionInput.value = String(result.draft_revision);
        lastSavedPayload = clonePayload(result.payload ?? formPayload(form));
        if (discardButton) {
            discardButton.classList.remove("admin-draft-disabled");
            discardButton.removeAttribute("aria-disabled");
            discardButton.removeAttribute("tabindex");
        }
        delete state.dataset.draftCreateUrl;
        delete state.dataset.draftBaseToken;
    };

    const reauthenticate = () => {
        const next = nextPath(windowObject);
        const loginUrl = state.dataset.loginUrl || "/login/";
        const separator = loginUrl.includes("?") ? "&" : "?";
        windowObject.location.assign(`${loginUrl}${separator}next=${encodeURIComponent(next)}`);
    };

    const persistConflictResolution = async (conflictData, choices = null, attempt = 0) => {
        const draft = conflictData.draft;
        const body = choices
            ? {
                expected_revision: draft.draft_revision,
                base_payload: conflictData.base_payload,
                payload: conflictData.local_payload,
                conflict_choices: choices,
            }
            : {
                expected_revision: draft.draft_revision,
                base_payload: draft.payload,
                payload: conflictData.merged_payload,
            };
        const response = await fetchFunction(state.dataset.draftSaveUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken(documentObject),
                "X-Admin-Draft-Next": nextPath(windowObject),
            },
            body: JSON.stringify(body),
        });
        if (response.status === 401) {
            reauthenticate();
            return { draftConflict: true };
        }
        if (response.status === 409) {
            const latestConflict = await response.json();
            if (Array.isArray(latestConflict.conflicts) && latestConflict.conflicts.length === 0 && attempt < 2) {
                setDraftConflictPending();
                return persistConflictResolution(latestConflict, null, attempt + 1);
            }
            if (Array.isArray(latestConflict.conflicts) && latestConflict.conflicts.length > 0) {
                setDraftConflictPending();
                setDraftRevision(latestConflict.draft.draft_revision);
                setStatus("draft-conflict");
                renderDraftConflictPanel(documentObject, latestConflict.conflicts, (nextChoices) => (
                    persistConflictResolution(latestConflict, nextChoices)
                ));
                return { draftConflict: true };
            }
            throw new Error("The draft kept changing while conflicts were resolved. Try again.");
        }
        if (!response.ok) throw new Error(`Draft conflict resolution failed: ${response.status}`);

        const result = await response.json();
        setDraftRevision(result.draft_revision);
        lastSavedPayload = clonePayload(result.payload ?? body.payload);
        dirty = false;
        setStatus("merged");
        reloadDraftForm(result.id, result.resolved ? "resolved" : "merged");
        return { draftReloaded: true };
    };

    const handleDraftSaveConflict = async (conflictData) => {
        if (!conflictData.draft || !Array.isArray(conflictData.conflicts)) {
            setStatus("draft-conflict");
            return { draftConflict: true };
        }
        setDraftRevision(conflictData.draft.draft_revision);
        if (conflictData.conflicts.length === 0) {
            setDraftConflictPending();
            return persistConflictResolution(conflictData);
        }
        setDraftConflictPending();
        setStatus("draft-conflict");
        renderDraftConflictPanel(documentObject, conflictData.conflicts, (choices) => (
            persistConflictResolution(conflictData, choices)
        ));
        return { draftConflict: true };
    };

    const save = ({ keepalive = false, skipAttachment = false } = {}) => {
        if (!persistenceEnabled) return Promise.resolve(false);
        if (draftConflictPending) return Promise.resolve(false);
        if (state.dataset.draftCreateConflict === "true") return Promise.resolve(false);
        if (saving) return saving;
        if (!dirty && !keepalive) return Promise.resolve(true);

        setStatus("saving");
        let submittedPayload;
        const saveRequest = async () => {
            if (attachmentUpload && !skipAttachment) await attachmentUpload;
            submittedPayload = formPayload(form);
            if (!state.dataset.draftSaveUrl) {
                const response = await fetchFunction(state.dataset.draftCreateUrl, {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": csrfToken(documentObject),
                        "X-Admin-Draft-Next": nextPath(windowObject),
                    },
                    body: JSON.stringify({
                        base_token: state.dataset.draftBaseToken,
                        payload: submittedPayload,
                    }),
                });
                if (response.status === 401) {
                    reauthenticate();
                    throw new Error("Admin session expired.");
                }
                if (response.status === 409) {
                    state.dataset.draftCreateConflict = "true";
                    setStatus("create-conflict");
                    return { draftCreateConflict: true };
                }
                if (!response.ok) throw new Error(`Draft creation failed: ${response.status}`);
                applyDraftResult(await response.json());
                dirty = false;
                setStatus("saved");
                return { draftCreated: true };
            }
            const response = await fetchFunction(state.dataset.draftSaveUrl, {
                method: "POST",
                credentials: "same-origin",
                keepalive,
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken(documentObject),
                    "X-Admin-Draft-Next": nextPath(windowObject),
                },
                body: JSON.stringify({
                    expected_revision: Number(state.dataset.draftRevision),
                    base_payload: lastSavedPayload,
                    payload: submittedPayload,
                }),
            });
            if (response.status === 409) {
                return handleDraftSaveConflict(await response.json());
            }
            return response;
        };
        saving = saveRequest().then(async (response) => {
            if (response?.draftCreated) return true;
            if (response?.draftCreateConflict) return false;
            if (response?.draftConflict || response?.draftReloaded) return false;
            if (response.status === 401) {
                reauthenticate();
                throw new Error("Admin session expired.");
            }
            if (!response.ok) throw new Error(`Draft save failed: ${response.status}`);
            const result = await response.json();
            setDraftRevision(result.draft_revision);
            lastSavedPayload = clonePayload(result.payload ?? submittedPayload);
            dirty = false;
            if (result.merged || result.resolved) {
                setStatus("saved");
                reloadDraftForm(result.id, result.resolved ? "resolved" : "merged");
                return false;
            }
            setStatus("saved");
            return true;
        }).catch((error) => {
            if (draftConflictPending && !documentObject.querySelector("#admin-draft-save-conflict-panel")?.childElementCount) {
                clearDraftConflictPending();
            }
            setStatus("save-failed");
            throw error;
        }).finally(() => {
            saving = null;
        });
        return saving;
    };

    const uploadAttachment = (fileInput) => {
        const file = fileInput.files?.[0];
        if (!file) return Promise.resolve(true);
        const body = new FormData();
        body.append("file", file);
        body.append("field_name", fileInput.name);
        setStatus("uploading");
        attachmentUpload = (async () => {
            if (!state.dataset.draftAttachmentUrl) {
                dirty = true;
                await save({ skipAttachment: true });
            }
            return fetchFunction(state.dataset.draftAttachmentUrl, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "X-CSRFToken": csrfToken(documentObject),
                    "X-Admin-Draft-Next": nextPath(windowObject),
                },
                body,
            });
        })().then(async (response) => {
            if (response.status === 401) {
                reauthenticate();
                throw new Error("Admin session expired.");
            }
            if (!response.ok) throw new Error(`Draft attachment upload failed: ${response.status}`);
            const result = await response.json();
            setDraftRevision(result.draft_revision);
            dirty = true;
            setStatus("unsaved");
            return true;
        }).catch((error) => {
            setStatus("save-failed");
            throw error;
        }).finally(() => {
            attachmentUpload = null;
        });
        return attachmentUpload;
    };

    const scheduleSave = (event) => {
        if (draftConflictPending || event?.target?.closest?.("[data-admin-draft-conflict-control]")) return;
        dirty = true;
        setStatus("unsaved");
        windowObject.clearTimeout(saveTimer);
        saveTimer = windowObject.setTimeout(() => {
            save().catch(() => undefined);
        }, SAVE_DELAY_MS);
    };

    const flush = async () => {
        try {
            if (attachmentUpload) await attachmentUpload;
            return await save();
        } catch {
            return false;
        }
    };

    const discardedFormUrl = () => {
        const url = new URL(windowObject.location.href);
        url.searchParams.delete("draft");
        url.searchParams.delete("view_current");
        return `${url.pathname}${url.search}${url.hash}`;
    };

    const discard = async () => {
        if (!state.dataset.draftDiscardUrl) return;
        if (!windowObject.confirm("Discard this draft? This cannot be undone.")) return;
        windowObject.clearTimeout(saveTimer);
        const response = await fetchFunction(state.dataset.draftDiscardUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "X-CSRFToken": csrfToken(documentObject),
                "X-Admin-Draft-Next": nextPath(windowObject),
            },
        });
        if (response.status === 401) {
            reauthenticate();
            return;
        }
        if (!response.ok) {
            setStatus("discard-failed");
            return;
        }
        windowObject.location.assign(discardedFormUrl());
    };

    const handleClick = (event) => {
        const link = event.target.closest?.("a[href]");
        if (!link || link.target || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
            return;
        }
        if (draftConflictPending) {
            event.preventDefault();
            setStatus("draft-conflict");
            return;
        }
        if (!dirty && !saving) return;
        const url = new URL(link.href, windowObject.location.href);
        if (url.origin !== windowObject.location.origin) return;
        event.preventDefault();
        flush().then((saved) => {
            if (saved) windowObject.location.assign(url.href);
        });
    };

    const unloadFlush = () => {
        if (dirty || saving) save({ keepalive: true }).catch(() => undefined);
    };
    const handleVisibilityChange = () => {
        if (documentObject.visibilityState === "hidden") unloadFlush();
    };

    if (persistenceEnabled) {
        form.addEventListener("input", scheduleSave);
        form.addEventListener("change", scheduleSave);
    }
    let submittingAfterFlush = false;
    const handleSubmit = (event) => {
        if (!persistenceEnabled || submittingAfterFlush || (!dirty && !saving && !attachmentUpload)) return;
        event.preventDefault();
        windowObject.clearTimeout(saveTimer);
        const submitter = event.submitter;
        flush().then((saved) => {
            if (!saved) return;
            submittingAfterFlush = true;
            try {
                if (submitter) form.requestSubmit(submitter);
                else form.requestSubmit();
            } finally {
                submittingAfterFlush = false;
            }
        });
    };
    if (persistenceEnabled) form.addEventListener("submit", handleSubmit);
    const handleDiscardClick = (event) => {
        event.preventDefault();
        discard();
    };
    discardButton?.addEventListener("click", handleDiscardClick);
    const fileInput = form.querySelector("input[type='file'][name]");
    const handleFileChange = () => uploadAttachment(fileInput).catch(() => undefined);
    if (persistenceEnabled) {
        fileInput?.addEventListener("change", handleFileChange);
        documentObject.addEventListener("click", handleClick);
        documentObject.addEventListener("visibilitychange", handleVisibilityChange);
        windowObject.addEventListener("pagehide", unloadFlush);
        windowObject.addEventListener("beforeunload", unloadFlush);
    }

    const destroy = () => {
        windowObject.clearTimeout(saveTimer);
        if (persistenceEnabled) {
            form.removeEventListener("input", scheduleSave);
            form.removeEventListener("change", scheduleSave);
            form.removeEventListener("submit", handleSubmit);
        }
        discardButton?.removeEventListener("click", handleDiscardClick);
        if (persistenceEnabled) {
            fileInput?.removeEventListener("change", handleFileChange);
            documentObject.removeEventListener("click", handleClick);
            documentObject.removeEventListener("visibilitychange", handleVisibilityChange);
            windowObject.removeEventListener("pagehide", unloadFlush);
            windowObject.removeEventListener("beforeunload", unloadFlush);
        }
    };

    return { destroy, discard, flush, formPayload: () => formPayload(form), scheduleSave };
}

if (typeof document !== "undefined") {
    createAdminDraftTracker();
}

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

function renderAttachmentConflictPanel(documentObject, currentAttachment, localFile, onKeep, onReplace) {
    const panel = documentObject.querySelector("#admin-draft-attachment-conflict-panel");
    if (!panel) return;

    panel.replaceChildren();
    panel.hidden = false;
    panel.className = "admin-draft-conflict-panel";
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-labelledby", "admin-draft-attachment-conflict-title");

    const heading = documentObject.createElement("h2");
    heading.id = "admin-draft-attachment-conflict-title";
    heading.textContent = "A newer attachment is staged";
    panel.append(heading);

    const description = documentObject.createElement("p");
    description.textContent = "Another session changed the staged file. Choose which file should remain in the draft; neither file is published until you click Admin Save.";
    panel.append(description);

    const table = documentObject.createElement("table");
    table.className = "admin-draft-conflict-table";
    const header = documentObject.createElement("thead");
    const headerRow = documentObject.createElement("tr");
    ["File", "Currently staged", "Selected here"].forEach((text) => {
        const cell = documentObject.createElement("th");
        cell.scope = "col";
        cell.textContent = text;
        headerRow.append(cell);
    });
    header.append(headerRow);
    table.append(header);

    const row = documentObject.createElement("tr");
    const label = documentObject.createElement("th");
    label.scope = "row";
    label.textContent = currentAttachment?.field_name || localFile.name;
    row.append(label);
    [
        currentAttachment
            ? `${currentAttachment.original_filename} (${currentAttachment.size} bytes)`
            : "No staged file",
        `${localFile.name} (${localFile.size} bytes)`,
    ].forEach((text) => {
        const cell = documentObject.createElement("td");
        cell.textContent = text;
        row.append(cell);
    });
    const body = documentObject.createElement("tbody");
    body.append(row);
    table.append(body);
    panel.append(table);

    const keepButton = documentObject.createElement("button");
    keepButton.type = "button";
    keepButton.className = "button admin-draft-conflict-actions";
    keepButton.textContent = currentAttachment ? "Keep currently staged file" : "Keep no staged file";
    keepButton.dataset.adminDraftConflictControl = "true";
    keepButton.addEventListener("click", onKeep);
    panel.append(keepButton);

    const replaceButton = documentObject.createElement("button");
    replaceButton.type = "button";
    replaceButton.className = "button admin-draft-conflict-actions";
    replaceButton.textContent = "Use selected file";
    replaceButton.dataset.adminDraftConflictControl = "true";
    replaceButton.addEventListener("click", onReplace);
    panel.append(replaceButton);
}

function renderAttachmentUploadFailurePanel(documentObject, file, onRetry, onDiscard) {
    const panel = documentObject.querySelector("#admin-draft-attachment-error-panel");
    if (!panel) return;

    panel.replaceChildren();
    panel.hidden = false;
    panel.className = "admin-draft-conflict-panel";
    panel.setAttribute("role", "alert");

    const heading = documentObject.createElement("h2");
    heading.textContent = "Attachment not saved";
    panel.append(heading);

    const description = documentObject.createElement("p");
    description.textContent = `${file.name} could not be saved to this draft. Retry the upload or discard this selection before leaving the form.`;
    panel.append(description);

    const retryButton = documentObject.createElement("button");
    retryButton.type = "button";
    retryButton.className = "button admin-draft-conflict-actions";
    retryButton.textContent = "Retry upload";
    retryButton.dataset.adminDraftConflictControl = "true";
    retryButton.addEventListener("click", onRetry);
    panel.append(retryButton);

    const discardButton = documentObject.createElement("button");
    discardButton.type = "button";
    discardButton.className = "button admin-draft-conflict-actions";
    discardButton.textContent = "Discard selected file";
    discardButton.dataset.adminDraftConflictControl = "true";
    discardButton.addEventListener("click", onDiscard);
    panel.append(discardButton);
}

function formPayload(form) {
    const fields = {};
    const manyToMany = {};
    const inlines = {};
    const inlinePrefixes = [...form.querySelectorAll("input[name$='-TOTAL_FORMS']")]
        .map((input) => input.name.slice(0, -"-TOTAL_FORMS".length));
    const filterSourceFields = new Set(
        [...form.querySelectorAll("select[multiple][name]")]
            .filter((select) => select.classList.contains("filtered") && select.id.endsWith("_from"))
            .map((select) => select.name),
    );
    const multipleFields = new Set(
        [...form.querySelectorAll("select[multiple][name]")]
            .filter((select) => !select.disabled && !filterSourceFields.has(select.name))
            .map((select) => select.name),
    );
    multipleFields.forEach((name) => {
        manyToMany[name] = [];
    });

    const inlineMatch = (name) => {
        const prefix = inlinePrefixes.find((candidate) => name.startsWith(`${candidate}-`));
        if (!prefix) return null;
        const match = name.match(new RegExp(`^${prefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}-(\\d+)-(.+)$`));
        return match ? { prefix, index: Number(match[1]), field: match[2] } : null;
    };

    for (const [name, rawValue] of new FormData(form).entries()) {
        if (isExcludedField(name) || filterSourceFields.has(name)
            || name.endsWith("-TOTAL_FORMS") || name.endsWith("-INITIAL_FORMS")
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
        if (isExcludedField(input.name)) return;
        const inline = inlineMatch(input.name);
        if (inline) {
            inlines[inline.prefix] ??= [];
            inlines[inline.prefix][inline.index] ??= {};
            inlines[inline.prefix][inline.index][inline.field] = input.checked;
        } else {
            fields[input.name] = input.checked;
        }
    });

    inlinePrefixes.forEach((prefix) => {
        const totalForms = Number(form.querySelector(`input[name='${prefix}-TOTAL_FORMS']`)?.value || 0);
        if (totalForms > 0) {
            inlines[prefix] = Array.from(
                { length: totalForms },
                (_, index) => inlines[prefix]?.[index] || {},
            );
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
    let changeRevision = 0;
    let saving = null;
    let saveTimer = null;
    let attachmentUpload = null;
    let draftConflictPending = false;
    let attachmentConflictPending = false;
    let attachmentUploadFailed = false;
    let failedAttachmentFile = null;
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
                "attachment-conflict": "A staged attachment changed; choose which file to keep",
                "attachment-upload-failed": "Attachment upload failed; retry or discard the selected file",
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

    const queueSave = () => {
        windowObject.clearTimeout(saveTimer);
        saveTimer = windowObject.setTimeout(() => {
            saveTimer = null;
            save().catch(() => undefined);
        }, SAVE_DELAY_MS);
    };

    setStatus(!persistenceEnabled ? "disabled" : state.dataset.draftPending === "true" ? "not-saved" : "saved");

    const setDraftRevision = (revision) => {
        state.dataset.draftRevision = String(revision);
        const revisionInput = form.querySelector("input[name='_admin_draft_revision']");
        if (revisionInput) revisionInput.value = String(revision);
    };

    const getDraftAttachment = () => {
        try {
            return JSON.parse(state.dataset.draftAttachment || "null");
        } catch {
            return null;
        }
    };

    const setDraftAttachment = (attachment) => {
        state.dataset.draftAttachment = JSON.stringify(attachment ?? null);
    };

    const clearAttachmentConflictPanel = () => {
        const panel = documentObject.querySelector("#admin-draft-attachment-conflict-panel");
        if (panel) {
            panel.hidden = true;
            panel.replaceChildren();
        }
    };

    const clearAttachmentUploadFailurePanel = () => {
        const panel = documentObject.querySelector("#admin-draft-attachment-error-panel");
        if (panel) {
            panel.hidden = true;
            panel.replaceChildren();
        }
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
        const panels = [
            documentObject.querySelector("#admin-draft-save-conflict-panel"),
            documentObject.querySelector("#admin-draft-attachment-conflict-panel"),
        ];
        form.querySelectorAll("input:not([type='hidden']), select, textarea, button").forEach((control) => {
            if (panels.some((panel) => panel?.contains(control))) return;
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

    const applyDraftResult = (result, submittedPayload) => {
        state.dataset.draftId = result.id;
        setDraftRevision(result.draft_revision);
        state.dataset.draftSaveUrl = result.save_url;
        state.dataset.draftDiscardUrl = result.discard_url;
        state.dataset.draftAttachmentUrl = result.attachment_url;
        setDraftAttachment(result.attachment);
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
        lastSavedPayload = clonePayload(result.payload ?? submittedPayload ?? formPayload(form));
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

    const persistConflictResolution = async (conflictData, choices = null, attempt = 0, localPayload = null) => {
        const draft = conflictData.draft;
        const body = choices
            ? {
                expected_revision: draft.draft_revision,
                base_payload: conflictData.base_payload,
                payload: conflictData.local_payload,
                conflict_choices: choices,
            }
            : localPayload
                ? {
                    expected_revision: draft.draft_revision,
                    base_payload: conflictData.base_payload,
                    payload: localPayload,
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
        setDraftAttachment(result.attachment);
        lastSavedPayload = clonePayload(result.payload ?? body.payload);
        dirty = false;
        setStatus("merged");
        reloadDraftForm(result.id, result.resolved ? "resolved" : "merged");
        return { draftReloaded: true };
    };

    const handleDraftSaveConflict = async (conflictData, { hasNewerChanges = false, localPayload = null } = {}) => {
        if (!conflictData.draft || !Array.isArray(conflictData.conflicts)) {
            setStatus("draft-conflict");
            return { draftConflict: true };
        }
        setDraftRevision(conflictData.draft.draft_revision);
        if (hasNewerChanges) {
            setDraftConflictPending();
            return persistConflictResolution(conflictData, null, 0, localPayload);
        }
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
        if (attachmentConflictPending) return Promise.resolve(false);
        if (state.dataset.draftCreateConflict === "true") return Promise.resolve(false);
        if (saving) return saving;
        if (!dirty && !keepalive) return Promise.resolve(true);

        if (!attachmentUploadFailed) setStatus("saving");
        let submittedPayload;
        let submittedRevision = changeRevision;
        const saveRequest = async () => {
            if (attachmentUpload && !skipAttachment) {
                const uploaded = await attachmentUpload;
                if (uploaded === false && attachmentConflictPending) return { attachmentConflict: true };
            }
            submittedRevision = changeRevision;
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
                applyDraftResult(await response.json(), submittedPayload);
                dirty = changeRevision !== submittedRevision;
                setStatus(attachmentUploadFailed
                    ? "attachment-upload-failed"
                    : dirty ? "unsaved" : "saved");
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
                const conflictData = await response.json();
                return handleDraftSaveConflict(conflictData, {
                    hasNewerChanges: changeRevision !== submittedRevision,
                    localPayload: formPayload(form),
                });
            }
            return response;
        };
        saving = saveRequest().then(async (response) => {
            if (response?.draftCreated) return true;
            if (response?.draftCreateConflict) return false;
            if (response?.attachmentConflict) return false;
            if (response?.draftConflict || response?.draftReloaded) return false;
            if (response.status === 401) {
                reauthenticate();
                throw new Error("Admin session expired.");
            }
            if (!response.ok) throw new Error(`Draft save failed: ${response.status}`);
            const result = await response.json();
            setDraftRevision(result.draft_revision);
            setDraftAttachment(result.attachment);
            if (result.merged || result.resolved) {
                if (changeRevision !== submittedRevision) {
                    lastSavedPayload = clonePayload(submittedPayload);
                    dirty = true;
                    setStatus(attachmentUploadFailed ? "attachment-upload-failed" : "unsaved");
                    return true;
                }
                lastSavedPayload = clonePayload(result.payload ?? submittedPayload);
                dirty = false;
                if (attachmentUploadFailed) {
                    setStatus("attachment-upload-failed");
                    return true;
                }
                setStatus("saved");
                reloadDraftForm(result.id, result.resolved ? "resolved" : "merged");
                return false;
            }
            lastSavedPayload = clonePayload(result.payload ?? submittedPayload);
            dirty = changeRevision !== submittedRevision;
            setStatus(attachmentUploadFailed
                ? "attachment-upload-failed"
                : dirty ? "unsaved" : "saved");
            return true;
        }).catch((error) => {
            if (draftConflictPending && !documentObject.querySelector("#admin-draft-save-conflict-panel")?.childElementCount) {
                clearDraftConflictPending();
            }
            setStatus(attachmentUploadFailed ? "attachment-upload-failed" : "save-failed");
            throw error;
        }).finally(() => {
            saving = null;
            if (dirty && changeRevision !== submittedRevision && !draftConflictPending
                && state.dataset.draftCreateConflict !== "true") {
                queueSave();
            }
        });
        return saving;
    };

    const showAttachmentConflict = (fileInput, file, conflict) => {
        attachmentConflictPending = true;
        setDraftRevision(conflict.draft_revision);
        setDraftAttachment(conflict.attachment);
        setStatus("attachment-conflict");
        renderAttachmentConflictPanel(
            documentObject,
            conflict.attachment,
            file,
            () => {
                fileInput.value = "";
                attachmentConflictPending = false;
                attachmentUploadFailed = false;
                failedAttachmentFile = null;
                clearAttachmentUploadFailurePanel();
                clearAttachmentConflictPanel();
                if (dirty) {
                    setStatus("unsaved");
                    queueSave();
                } else {
                    setStatus("saved");
                }
            },
            () => {
                attachmentConflictPending = false;
                clearAttachmentConflictPanel();
                uploadAttachment(fileInput, {
                    file,
                    expectedRevision: conflict.draft_revision,
                    expectedAttachment: conflict.attachment,
                }).catch(() => undefined);
            },
        );
    };

    const uploadAttachment = (fileInput, options = {}) => {
        const file = options.file ?? fileInput.files?.[0];
        if (!file) return Promise.resolve(true);
        attachmentUploadFailed = false;
        failedAttachmentFile = null;
        clearAttachmentUploadFailurePanel();
        setStatus("uploading");
        attachmentUpload = (async () => {
            if (!state.dataset.draftAttachmentUrl) {
                dirty = true;
                const created = await save({ skipAttachment: true });
                if (!created || !state.dataset.draftAttachmentUrl) {
                    throw new Error("The draft could not be created before staging its attachment.");
                }
            }
            const body = new FormData();
            body.append("file", file);
            body.append("field_name", fileInput.name);
            body.append("expected_revision", String(
                options.expectedRevision ?? Number(state.dataset.draftRevision),
            ));
            const expectedAttachment = options.expectedAttachment !== undefined
                ? options.expectedAttachment
                : getDraftAttachment();
            body.append("expected_attachment", JSON.stringify(expectedAttachment));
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
            if (response.status === 409) {
                showAttachmentConflict(fileInput, file, await response.json());
                return false;
            }
            if (!response.ok) throw new Error(`Draft attachment upload failed: ${response.status}`);
            const result = await response.json();
            attachmentUploadFailed = false;
            failedAttachmentFile = null;
            clearAttachmentUploadFailurePanel();
            setDraftRevision(result.draft_revision);
            setDraftAttachment(result.attachment);
            dirty = true;
            setStatus("unsaved");
            queueSave();
            return true;
        }).catch((error) => {
            if (state.dataset.draftCreateConflict === "true") {
                setStatus("create-conflict");
                throw error;
            }
            attachmentUploadFailed = true;
            failedAttachmentFile = file;
            setStatus("attachment-upload-failed");
            renderAttachmentUploadFailurePanel(
                documentObject,
                file,
                () => {
                    const retryFile = failedAttachmentFile;
                    if (!retryFile) return;
                    attachmentUploadFailed = false;
                    failedAttachmentFile = null;
                    clearAttachmentUploadFailurePanel();
                    uploadAttachment(fileInput, { file: retryFile }).catch(() => undefined);
                },
                () => {
                    failedAttachmentFile = null;
                    attachmentUploadFailed = false;
                    fileInput.value = "";
                    clearAttachmentUploadFailurePanel();
                    if (dirty) {
                        setStatus("unsaved");
                        queueSave();
                    } else {
                        setStatus("saved");
                    }
                },
            );
            throw error;
        }).finally(() => {
            attachmentUpload = null;
        });
        return attachmentUpload;
    };

    const scheduleSave = (event) => {
        if (draftConflictPending || event?.target?.closest?.("[data-admin-draft-conflict-control]")) return;
        dirty = true;
        changeRevision += 1;
        if (!attachmentConflictPending) {
            if (!attachmentUploadFailed) setStatus("unsaved");
            queueSave();
        }
    };

    const flush = async () => {
        windowObject.clearTimeout(saveTimer);
        saveTimer = null;
        try {
            while (true) {
                if (draftConflictPending || attachmentConflictPending || attachmentUploadFailed
                    || state.dataset.draftCreateConflict === "true") return false;
                if (attachmentUpload) {
                    const uploaded = await attachmentUpload;
                    if (uploaded === false && attachmentConflictPending) return false;
                }
                if (!dirty && !saving) return true;
                if (!await save()) return false;
            }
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
        if (attachmentUploadFailed) {
            event.preventDefault();
            setStatus("attachment-upload-failed");
            return;
        }
        if (draftConflictPending || attachmentConflictPending) {
            event.preventDefault();
            setStatus(draftConflictPending ? "draft-conflict" : "attachment-conflict");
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
        if (attachmentUploadFailed) {
            event.preventDefault();
            setStatus("attachment-upload-failed");
            return;
        }
        if (attachmentConflictPending) {
            event.preventDefault();
            setStatus("attachment-conflict");
            return;
        }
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
    const handleFileChange = () => {
        const file = fileInput.files?.[0];
        if (!file) return;
        if (attachmentConflictPending) {
            showAttachmentConflict(fileInput, file, {
                draft_revision: Number(state.dataset.draftRevision),
                attachment: getDraftAttachment(),
            });
            return;
        }
        uploadAttachment(fileInput).catch(() => undefined);
    };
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

const EXCLUDED_FIELDS = new Set([
    "csrfmiddlewaretoken",
    "_admin_draft_id",
    "_save",
    "_continue",
    "_addanother",
    "_saveasnew",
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
        if (EXCLUDED_FIELDS.has(name) || name.endsWith("-TOTAL_FORMS") || name.endsWith("-INITIAL_FORMS")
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
        if (!EXCLUDED_FIELDS.has(input.name) && !inlineMatch(input.name)) {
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
                "save-failed": "Draft save failed",
                saved: "Draft saved",
                "not-saved": "Draft not saved",
                saving: "Saving draft…",
                unsaved: "Unsaved draft changes",
                uploading: "Saving draft attachment…",
            }[status] || status;
        }
    };

    setStatus(!persistenceEnabled ? "disabled" : state.dataset.draftPending === "true" ? "not-saved" : "saved");

    const applyDraftResult = (result) => {
        state.dataset.draftId = result.id;
        state.dataset.draftRevision = String(result.draft_revision);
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

    const save = ({ keepalive = false, skipAttachment = false } = {}) => {
        if (!persistenceEnabled) return Promise.resolve(false);
        if (state.dataset.draftCreateConflict === "true") return Promise.resolve(false);
        if (saving) return saving;
        if (!dirty && !keepalive) return Promise.resolve(true);

        setStatus("saving");
        const saveRequest = async () => {
            if (attachmentUpload && !skipAttachment) await attachmentUpload;
            const body = JSON.stringify({
                expected_revision: Number(state.dataset.draftRevision),
                payload: formPayload(form),
            });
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
                        payload: formPayload(form),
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
            return fetchFunction(state.dataset.draftSaveUrl, {
                method: "POST",
                credentials: "same-origin",
                keepalive,
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken(documentObject),
                    "X-Admin-Draft-Next": nextPath(windowObject),
                },
                body,
            });
        };
        saving = saveRequest().then(async (response) => {
            if (response?.draftCreated) return true;
            if (response?.draftCreateConflict) return false;
            if (response.status === 401) {
                reauthenticate();
                throw new Error("Admin session expired.");
            }
            if (!response.ok) throw new Error(`Draft save failed: ${response.status}`);
            const result = await response.json();
            state.dataset.draftRevision = String(result.draft_revision);
            dirty = false;
            setStatus("saved");
            return true;
        }).catch((error) => {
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
        })().then((response) => {
            if (response.status === 401) {
                reauthenticate();
                throw new Error("Admin session expired.");
            }
            if (!response.ok) throw new Error(`Draft attachment upload failed: ${response.status}`);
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

    const scheduleSave = () => {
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

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createAdminDraftTracker } from "./adminDrafts";

function createPage() {
    document.body.innerHTML = `
        <div
            id="admin-draft-state"
            data-draft-revision="0"
            data-draft-attachment="null"
            data-draft-save-url="/admin/drafts/1/save/"
            data-draft-discard-url="/admin/drafts/1/discard/"
            data-draft-attachment-url="/admin/drafts/1/attachment/"
        ></div>
        <div id="admin-draft-save-conflict-panel" hidden></div>
        <div id="admin-draft-attachment-conflict-panel" hidden></div>
        <div id="admin-draft-attachment-error-panel" hidden></div>
        <form id="publiclink_form" method="post">
            <input name="title" value="Draft title">
            <input name="enabled" type="checkbox" checked>
            <select name="subjects" multiple><option value="1" selected>One</option><option value="2">Two</option></select>
            <select id="id_subjects_from" name="subjects_old" class="filtered" multiple><option value="3">Source-only</option></select>
            <input name="rows-TOTAL_FORMS" value="1">
            <input name="rows-INITIAL_FORMS" value="0">
            <input name="rows-0-name" value="Inline value">
            <input name="rows-0-enabled" type="checkbox" checked>
            <input name="file_upload" type="file">
            <button type="submit" name="_save">Save</button>
        </form>
        <a id="admin-draft-discard" href="#">Discard draft</a>
        <span id="admin-draft-status" role="status">Draft saved</span>
    `;
}

describe("admin draft tracker", () => {
    beforeEach(() => {
        createPage();
        const logoutForm = document.createElement("form");
        logoutForm.id = "oidc_logout";
        logoutForm.method = "post";
        document.body.prepend(logoutForm);
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.useRealTimers();
        document.body.innerHTML = "";
    });

    it("serializes form values and saves only the draft after debounce", async () => {
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ draft_revision: 1 }) });
        const tracker = createAdminDraftTracker({ fetchFunction });
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));

        vi.advanceTimersByTime(750);
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));

        const request = fetchFunction.mock.calls[0][1];
        const payload = JSON.parse(request.body).payload;
        expect(payload.fields).toEqual({ title: "Draft title", enabled: true });
        expect(payload.many_to_many.subjects).toEqual(["1"]);
        expect(payload.many_to_many).not.toHaveProperty("subjects_old");
        expect(payload.inlines.rows[0]).toEqual({ name: "Inline value", enabled: true });
        expect(tracker.formPayload().fields.title).toBe("Draft title");
        await vi.waitFor(() => expect(document.querySelector("#admin-draft-status").textContent).toBe("Draft saved"));
        tracker.destroy();
    });

    it("preserves empty multiple-selects and unchecked inline checkboxes", () => {
        const tracker = createAdminDraftTracker({ fetchFunction: vi.fn() });
        const subjects = document.querySelector("select[name='subjects']");
        [...subjects.options].forEach((option) => {
            option.selected = false;
        });
        document.querySelector("input[name='rows-0-enabled']").checked = false;

        const payload = tracker.formPayload();

        expect(payload.many_to_many.subjects).toEqual([]);
        expect(payload.inlines.rows[0].enabled).toBe(false);
        tracker.destroy();
    });

    it("sends edits made while an autosave is in flight before reporting saved", async () => {
        let resolveFirstSave;
        const latestPayload = {
            fields: { title: "Second value", enabled: true },
            many_to_many: { subjects: ["1"] },
            inlines: { rows: [{ name: "Inline value", enabled: true }] },
        };
        const fetchFunction = vi.fn()
            .mockImplementationOnce(() => new Promise((resolve) => {
                resolveFirstSave = resolve;
            }))
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({ draft_revision: 2, payload: latestPayload }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const title = document.querySelector("input[name='title']");
        title.value = "First value";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);
        expect(fetchFunction).toHaveBeenCalledTimes(1);

        title.value = "Second value";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);
        const flush = tracker.flush();
        resolveFirstSave({
            ok: true,
            status: 200,
            json: async () => ({
                draft_revision: 1,
                payload: { ...tracker.formPayload(), fields: { ...tracker.formPayload().fields, title: "First value" } },
            }),
        });

        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(2));
        const firstBody = JSON.parse(fetchFunction.mock.calls[0][1].body);
        const secondBody = JSON.parse(fetchFunction.mock.calls[1][1].body);
        expect(firstBody.payload.fields.title).toBe("First value");
        expect(secondBody.base_payload.fields.title).toBe("First value");
        expect(secondBody.payload.fields.title).toBe("Second value");
        await flush;

        expect(document.querySelector("#admin-draft-status").textContent).toBe("Draft saved");
        tracker.destroy();
    });

    it("auto-merges disjoint stale draft changes and reloads the merged draft", async () => {
        const state = document.querySelector("#admin-draft-state");
        state.dataset.draftRevision = "1";
        const localPayload = {
            fields: { title: "Local title", enabled: true },
            inlines: { rows: [{ name: "Inline value" }] },
        };
        const latestPayload = {
            fields: { title: "Draft title", enabled: true, summary: "Remote summary" },
            inlines: { rows: [{ name: "Inline value" }] },
        };
        const mergedPayload = {
            fields: { title: "Local title", enabled: true, summary: "Remote summary" },
            inlines: { rows: [{ name: "Inline value" }] },
        };
        const assign = vi.fn();
        const windowObject = {
            clearTimeout: window.clearTimeout,
            confirm: window.confirm,
            location: {
                href: "http://localhost/admin/resources/publiclink/change/1/",
                origin: "http://localhost",
                pathname: "/admin/resources/publiclink/change/1/",
                search: "",
                assign,
            },
            setTimeout: window.setTimeout,
            addEventListener: window.addEventListener,
            removeEventListener: window.removeEventListener,
        };
        const fetchFunction = vi.fn()
            .mockResolvedValueOnce({
                ok: false,
                status: 409,
                json: async () => ({
                    draft: { id: "draft-1", draft_revision: 2, payload: latestPayload },
                    base_payload: {
                        fields: { title: "Draft title", enabled: true },
                        inlines: { rows: [{ name: "Inline value" }] },
                    },
                    local_payload: localPayload,
                    merged_payload: mergedPayload,
                    conflicts: [],
                }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({ id: "draft-1", draft_revision: 3, payload: mergedPayload }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction, windowObject });
        const title = document.querySelector("input[name='title']");
        title.value = "Local title";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);

        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(2));

        const originalRequest = JSON.parse(fetchFunction.mock.calls[0][1].body);
        const mergedRequest = JSON.parse(fetchFunction.mock.calls[1][1].body);
        expect(originalRequest.base_payload.fields.title).toBe("Draft title");
        expect(originalRequest.payload.fields.title).toBe("Local title");
        expect(mergedRequest.expected_revision).toBe(2);
        expect(mergedRequest.base_payload.fields.summary).toBe("Remote summary");
        expect(mergedRequest.payload.fields).toEqual(mergedPayload.fields);
        await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(
            "http://localhost/admin/resources/publiclink/change/1/?draft=draft-1&draft_merge=merged",
        ));
        tracker.destroy();
    });

    it("shows overlapping stale-draft changes and submits the user's resolution", async () => {
        const state = document.querySelector("#admin-draft-state");
        state.dataset.draftRevision = "1";
        const latestPayload = { fields: { title: "Latest title", enabled: true } };
        const localPayload = { fields: { title: "Local title", enabled: true } };
        const assign = vi.fn();
        const windowObject = {
            clearTimeout: window.clearTimeout,
            confirm: window.confirm,
            location: {
                href: "http://localhost/admin/resources/publiclink/change/1/",
                origin: "http://localhost",
                pathname: "/admin/resources/publiclink/change/1/",
                search: "",
                assign,
            },
            setTimeout: window.setTimeout,
            addEventListener: window.addEventListener,
            removeEventListener: window.removeEventListener,
        };
        const fetchFunction = vi.fn()
            .mockResolvedValueOnce({
                ok: false,
                status: 409,
                json: async () => ({
                    draft: { id: "draft-1", draft_revision: 2, payload: latestPayload },
                    base_payload: { fields: { title: "Base title", enabled: true } },
                    local_payload: localPayload,
                    merged_payload: localPayload,
                    conflicts: [{
                        path: "fields.title",
                        display_path: "title",
                        base: "Base title",
                        current: "Latest title",
                        draft: "Local title",
                        base_present: true,
                        current_present: true,
                        draft_present: true,
                        base_display: "Base title",
                        current_display: "Latest title",
                        draft_display: "Local title",
                    }],
                }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({ id: "draft-1", draft_revision: 3, payload: latestPayload, resolved: true }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction, windowObject });
        const title = document.querySelector("input[name='title']");
        title.value = "Local title";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        title.dispatchEvent(new Event("change", { bubbles: true }));
        vi.advanceTimersByTime(750);
        await vi.waitFor(() => expect(document.querySelector("#admin-draft-save-conflict-panel").hidden).toBe(false));
        expect(title.disabled).toBe(true);
        expect(fetchFunction).toHaveBeenCalledTimes(1);
        vi.advanceTimersByTime(1500);
        expect(fetchFunction).toHaveBeenCalledTimes(1);
        const conflictPanel = document.querySelector("#admin-draft-save-conflict-panel");
        expect(conflictPanel.querySelector("tbody th").textContent).toBe("title");
        expect(conflictPanel.querySelector("button.button")).not.toBeNull();
        expect(conflictPanel.querySelector(".submit-row")).toBeNull();

        const latestChoice = document.querySelector(
            "input[name='_draft_save_conflict_choice_0'][value='current']",
        );
        latestChoice.checked = true;
        latestChoice.dispatchEvent(new Event("change", { bubbles: true }));
        document.querySelector("#admin-draft-save-conflict-panel button").click();

        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(2));
        const resolutionRequest = JSON.parse(fetchFunction.mock.calls[1][1].body);
        expect(resolutionRequest.expected_revision).toBe(2);
        expect(resolutionRequest.conflict_choices).toEqual({ "fields.title": "current" });
        expect(resolutionRequest.payload.fields.title).toBe("Local title");
        await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(
            "http://localhost/admin/resources/publiclink/change/1/?draft=draft-1&draft_merge=resolved",
        ));
        tracker.destroy();
    });

    it("creates a draft on the first changed-field save", async () => {
        const state = document.querySelector("#admin-draft-state");
        delete state.dataset.draftSaveUrl;
        state.dataset.draftCreateUrl = "/admin/drafts/create/";
        state.dataset.draftBaseToken = "signed-base-token";
        state.dataset.draftPending = "true";
        const discardButton = document.querySelector("#admin-draft-discard");
        discardButton.className = "admin-draft-disabled";
        discardButton.setAttribute("aria-disabled", "true");
        discardButton.setAttribute("tabindex", "-1");
        const fetchFunction = vi.fn().mockResolvedValue({
            ok: true,
            status: 201,
            json: async () => ({
                id: "created-draft",
                draft_revision: 0,
                save_url: "/admin/drafts/created-draft/save/",
                discard_url: "/admin/drafts/created-draft/discard/",
                attachment_url: "/admin/drafts/created-draft/attachment/",
            }),
        });
        const tracker = createAdminDraftTracker({ fetchFunction });
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));

        vi.advanceTimersByTime(750);
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        await vi.waitFor(() => expect(document.querySelector("#admin-draft-status").textContent).toBe("Draft saved"));

        expect(fetchFunction.mock.calls[0][0]).toBe("/admin/drafts/create/");
        expect(JSON.parse(fetchFunction.mock.calls[0][1].body).base_token).toBe("signed-base-token");
        expect(state.dataset.draftId).toBe("created-draft");
        expect(state.dataset.draftSaveUrl).toBe("/admin/drafts/created-draft/save/");
        expect(discardButton.className).toBe("");
        expect(discardButton.hasAttribute("aria-disabled")).toBe(false);
        expect(discardButton.hasAttribute("tabindex")).toBe(false);
        tracker.destroy();
    });

    it("flushes a lazy draft before explicit Admin Save and submits its draft ID", async () => {
        const state = document.querySelector("#admin-draft-state");
        delete state.dataset.draftSaveUrl;
        state.dataset.draftCreateUrl = "/admin/drafts/create/";
        state.dataset.draftBaseToken = "signed-base-token";
        state.dataset.draftPending = "true";
        const form = document.querySelector("#publiclink_form");
        const saveButton = form.querySelector("button[name='_save']");
        const requestSubmit = vi.fn();
        form.requestSubmit = requestSubmit;
        const fetchFunction = vi.fn().mockResolvedValue({
            ok: true,
            status: 201,
            json: async () => ({
                id: "published-draft",
                draft_revision: 0,
                save_url: "/admin/drafts/published-draft/save/",
                discard_url: "/admin/drafts/published-draft/discard/",
                attachment_url: "/admin/drafts/published-draft/attachment/",
            }),
        });
        const tracker = createAdminDraftTracker({ fetchFunction });
        form.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));
        const submitEvent = new SubmitEvent("submit", {
            bubbles: true,
            cancelable: true,
            submitter: saveButton,
        });

        form.dispatchEvent(submitEvent);

        expect(submitEvent.defaultPrevented).toBe(true);
        await vi.waitFor(() => expect(requestSubmit).toHaveBeenCalledWith(saveButton));
        expect(fetchFunction.mock.calls[0][0]).toBe("/admin/drafts/create/");
        expect(form.querySelector("input[name='_admin_draft_id']").value).toBe("published-draft");
        tracker.destroy();
    });

    it("does not start persistence when draft saving is disabled", async () => {
        const state = document.querySelector("#admin-draft-state");
        state.dataset.draftPersistenceEnabled = "false";
        const fetchFunction = vi.fn();
        const tracker = createAdminDraftTracker({ fetchFunction });

        expect(document.querySelector("#admin-draft-status").textContent).toBe("Draft saving disabled");
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);

        await Promise.resolve();
        expect(fetchFunction).not.toHaveBeenCalled();
        tracker.destroy();
    });

    it("does not silently overwrite an existing draft from a pending tab", async () => {
        const state = document.querySelector("#admin-draft-state");
        delete state.dataset.draftSaveUrl;
        state.dataset.draftCreateUrl = "/admin/drafts/create/";
        state.dataset.draftBaseToken = "signed-base-token";
        state.dataset.draftPending = "true";
        const fetchFunction = vi.fn().mockResolvedValue({
            ok: false,
            status: 409,
            json: async () => ({ detail: "A draft already exists." }),
        });
        const tracker = createAdminDraftTracker({ fetchFunction });
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));

        vi.advanceTimersByTime(750);
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        await vi.waitFor(() => expect(document.querySelector("#admin-draft-status").textContent).toBe(
            "A draft already exists; reload this page to continue.",
        ));
        expect(state.dataset.draftId).toBeUndefined();
        tracker.destroy();
    });

    it("waits for a successful draft save before following an internal link", async () => {
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ draft_revision: 1 }) });
        const link = document.createElement("a");
        link.href = "http://localhost/admin/next/";
        link.textContent = "Next";
        document.body.append(link);
        const assign = vi.fn();
        const windowObject = {
            clearTimeout: window.clearTimeout,
            confirm: window.confirm,
            location: {
                href: "http://localhost/admin/current/",
                origin: "http://localhost",
                pathname: "/admin/current/",
                search: "",
                assign,
            },
            setTimeout: window.setTimeout,
            addEventListener: window.addEventListener,
            removeEventListener: window.removeEventListener,
        };
        const tracker = createAdminDraftTracker({ fetchFunction, windowObject });
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));

        const click = new MouseEvent("click", { bubbles: true, cancelable: true });
        link.dispatchEvent(click);
        expect(click.defaultPrevented).toBe(true);
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        await vi.waitFor(() => expect(assign).toHaveBeenCalledWith("http://localhost/admin/next/"));
        expect(fetchFunction).toHaveBeenCalledTimes(1);
        tracker.destroy();
    });

    it("attempts a keepalive save when the document becomes hidden", async () => {
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ draft_revision: 1 }) });
        const tracker = createAdminDraftTracker({ fetchFunction });
        document.querySelector("input[name='title']").dispatchEvent(new Event("input", { bubbles: true }));
        Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
        document.dispatchEvent(new Event("visibilitychange"));

        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        expect(fetchFunction.mock.calls[0][1].keepalive).toBe(true);
        tracker.destroy();
    });

    it("uploads a selected file to the draft attachment endpoint immediately", async () => {
        const fetchFunction = vi.fn().mockResolvedValue({
            ok: true,
            status: 200,
            json: async () => ({
                draft_revision: 1,
                attachment: {
                    field_name: "file_upload",
                    original_filename: "draft.txt",
                    content_type: "text/plain",
                    size: 10,
                    sha256: "a".repeat(64),
                },
            }),
        });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const file = new File(["draft file"], "draft.txt", { type: "text/plain" });
        const fileInput = document.querySelector("input[name='file_upload']");
        Object.defineProperty(fileInput, "files", { configurable: true, value: [file] });

        fileInput.dispatchEvent(new Event("change", { bubbles: true }));

        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        const [url, options] = fetchFunction.mock.calls[0];
        expect(url).toBe("/admin/drafts/1/attachment/");
        expect(options.body.get("field_name")).toBe("file_upload");
        expect(options.body.get("file").name).toBe("draft.txt");
        expect(options.body.get("expected_revision")).toBe("0");
        expect(options.body.get("expected_attachment")).toBe("null");
        await vi.waitFor(() => expect(JSON.parse(
            document.querySelector("#admin-draft-state").dataset.draftAttachment,
        ).sha256).toBe("a".repeat(64)));
        tracker.destroy();
    });

    it("keeps failed attachment uploads blocking until retried or discarded", async () => {
        const attachment = {
            field_name: "file_upload",
            original_filename: "retry.txt",
            content_type: "text/plain",
            size: 5,
            sha256: "c".repeat(64),
        };
        const fetchFunction = vi.fn()
            .mockResolvedValueOnce({ ok: false, status: 500 })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    draft_revision: 1,
                    payload: {
                        fields: { title: "Edited while upload failed", enabled: true },
                        many_to_many: { subjects: ["1"] },
                        inlines: { rows: [{ name: "Inline value", enabled: true }] },
                    },
                    attachment: null,
                }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({ draft_revision: 2, attachment }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const fileInput = document.querySelector("input[name='file_upload']");
        Object.defineProperty(fileInput, "files", {
            configurable: true,
            value: [new File(["retry"], "retry.txt", { type: "text/plain" })],
        });
        fileInput.dispatchEvent(new Event("change", { bubbles: true }));

        const panel = document.querySelector("#admin-draft-attachment-error-panel");
        await vi.waitFor(() => expect(panel.hidden).toBe(false));
        expect(panel.textContent).toContain("retry.txt");
        const title = document.querySelector("input[name='title']");
        title.value = "Edited while upload failed";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);
        expect(await tracker.flush()).toBe(false);
        expect(fetchFunction).toHaveBeenCalledTimes(2);
        expect(fetchFunction.mock.calls[1][0]).toBe("/admin/drafts/1/save/");
        expect(document.querySelector("#admin-draft-status").textContent)
            .toContain("retry or discard");

        const link = document.createElement("a");
        link.href = "http://localhost/admin/next/";
        document.body.append(link);
        const click = new MouseEvent("click", { bubbles: true, cancelable: true });
        link.dispatchEvent(click);
        expect(click.defaultPrevented).toBe(true);

        panel.querySelector("button").click();
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(3));
        await vi.waitFor(() => expect(JSON.parse(
            document.querySelector("#admin-draft-state").dataset.draftAttachment,
        ).original_filename).toBe("retry.txt"));
        expect(panel.hidden).toBe(true);
        tracker.destroy();
    });

    it("keeps failed attachment uploads blocking until the user retries or discards", async () => {
        const attachment = {
            field_name: "file_upload",
            original_filename: "retry.txt",
            content_type: "text/plain",
            size: 5,
            sha256: "c".repeat(64),
        };
        const fetchFunction = vi.fn()
            .mockResolvedValueOnce({ ok: false, status: 500 })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    draft_revision: 1,
                    payload: {
                        fields: { title: "Edited while upload failed", enabled: true },
                        many_to_many: { subjects: ["1"] },
                        inlines: { rows: [{ name: "Inline value", enabled: true }] },
                    },
                    attachment: null,
                }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({ draft_revision: 2, attachment }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const fileInput = document.querySelector("input[name='file_upload']");
        Object.defineProperty(fileInput, "files", {
            configurable: true,
            value: [new File(["retry"], "retry.txt", { type: "text/plain" })],
        });
        fileInput.dispatchEvent(new Event("change", { bubbles: true }));

        const panel = document.querySelector("#admin-draft-attachment-error-panel");
        await vi.waitFor(() => expect(panel.hidden).toBe(false));
        expect(panel.textContent).toContain("retry.txt");
        const title = document.querySelector("input[name='title']");
        title.value = "Edited while upload failed";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);

        expect(fetchFunction).toHaveBeenCalledTimes(2);
        expect(fetchFunction.mock.calls[1][0]).toBe("/admin/drafts/1/save/");
        expect(document.querySelector("#admin-draft-status").textContent)
            .toContain("retry or discard");
        expect(await tracker.flush()).toBe(false);
        const submit = new Event("submit", { bubbles: true, cancelable: true });
        document.querySelector("form[id$='_form']").dispatchEvent(submit);
        expect(submit.defaultPrevented).toBe(true);

        const link = document.createElement("a");
        link.href = "http://localhost/admin/next/";
        document.body.append(link);
        const click = new MouseEvent("click", { bubbles: true, cancelable: true });
        link.dispatchEvent(click);
        expect(click.defaultPrevented).toBe(true);

        panel.querySelector("button").click();
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(3));
        await vi.waitFor(() => expect(JSON.parse(
            document.querySelector("#admin-draft-state").dataset.draftAttachment,
        ).original_filename).toBe("retry.txt"));
        expect(panel.hidden).toBe(true);
        tracker.destroy();
    });

    it("asks before replacing a newer attachment staged by another session", async () => {
        const latestAttachment = {
            field_name: "file_upload",
            original_filename: "other-tab.pdf",
            content_type: "application/pdf",
            size: 12,
            sha256: "b".repeat(64),
        };
        const fetchFunction = vi.fn()
            .mockResolvedValueOnce({
                ok: false,
                status: 409,
                json: async () => ({ draft_revision: 2, attachment: latestAttachment }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    draft_revision: 3,
                    attachment: {
                        field_name: "file_upload",
                        original_filename: "draft.txt",
                        content_type: "text/plain",
                        size: 10,
                        sha256: "a".repeat(64),
                    },
                }),
            });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const file = new File(["draft file"], "draft.txt", { type: "text/plain" });
        const fileInput = document.querySelector("input[name='file_upload']");
        Object.defineProperty(fileInput, "files", { configurable: true, value: [file] });
        fileInput.dispatchEvent(new Event("change", { bubbles: true }));

        const panel = document.querySelector("#admin-draft-attachment-conflict-panel");
        await vi.waitFor(() => expect(panel.hidden).toBe(false));
        expect(panel.textContent).toContain("other-tab.pdf");
        expect(panel.textContent).toContain("draft.txt");
        expect(document.querySelector("#admin-draft-status").textContent)
            .toContain("choose which file");

        const title = document.querySelector("input[name='title']");
        title.value = "Edited while choosing attachment";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        vi.advanceTimersByTime(750);
        await Promise.resolve();
        expect(document.querySelector("#admin-draft-status").textContent)
            .toContain("choose which file");
        expect(fetchFunction).toHaveBeenCalledTimes(1);

        panel.querySelector("button:last-child").click();
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(2));
        const replacementRequest = fetchFunction.mock.calls[1][1].body;
        expect(replacementRequest.get("expected_revision")).toBe("2");
        expect(JSON.parse(replacementRequest.get("expected_attachment"))).toEqual(latestAttachment);
        expect(replacementRequest.get("file").name).toBe("draft.txt");
        tracker.destroy();
    });

    it("keeps the newer staged attachment when that choice is selected", async () => {
        const latestAttachment = {
            field_name: "file_upload",
            original_filename: "other-tab.pdf",
            content_type: "application/pdf",
            size: 12,
            sha256: "b".repeat(64),
        };
        const fetchFunction = vi.fn().mockResolvedValue({
            ok: false,
            status: 409,
            json: async () => ({ draft_revision: 2, attachment: latestAttachment }),
        });
        const tracker = createAdminDraftTracker({ fetchFunction });
        const fileInput = document.querySelector("input[name='file_upload']");
        Object.defineProperty(fileInput, "files", {
            configurable: true,
            value: [new File(["local"], "local.pdf", { type: "application/pdf" })],
        });
        fileInput.dispatchEvent(new Event("change", { bubbles: true }));
        const panel = document.querySelector("#admin-draft-attachment-conflict-panel");
        await vi.waitFor(() => expect(panel.hidden).toBe(false));

        panel.querySelector("button:first-of-type").click();

        expect(panel.hidden).toBe(true);
        expect(fileInput.value).toBe("");
        expect(JSON.parse(document.querySelector("#admin-draft-state").dataset.draftAttachment))
            .toEqual(latestAttachment);
        expect(fetchFunction).toHaveBeenCalledTimes(1);
        tracker.destroy();
    });

    it("reloads the current form as canonical content after discarding", async () => {
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true, status: 200 });
        const assign = vi.fn();
        const windowObject = {
            clearTimeout: window.clearTimeout,
            confirm: () => true,
            location: {
                href: "http://localhost/admin/resources/publiclink/add/?draft=1&foo=bar",
                origin: "http://localhost",
                pathname: "/admin/resources/publiclink/add/",
                search: "?draft=1&foo=bar",
                assign,
            },
            setTimeout: window.setTimeout,
            addEventListener: window.addEventListener,
            removeEventListener: window.removeEventListener,
        };
        const tracker = createAdminDraftTracker({ fetchFunction, windowObject });

        document.querySelector("#admin-draft-discard").dispatchEvent(new MouseEvent("click", { bubbles: true }));

        await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(
            "/admin/resources/publiclink/add/?foo=bar",
        ));
        tracker.destroy();
    });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createSessionActivityTracker } from "./sessionActivity";

function createDocument({ enabled = "true", url = "/session/activity/" } = {}) {
    const listeners = new Map();
    return {
        body: {
            dataset: {
                sessionActivityEnabled: enabled,
                sessionActivityUrl: url,
            },
        },
        cookie: "csrftoken=test-token",
        addEventListener: (event, listener) => listeners.set(event, listener),
        dispatch(event) {
            listeners.get(event)?.();
        },
        listenerCount: () => listeners.size,
    };
}

describe("session activity tracker", () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it("does not attach listeners when disabled", () => {
        const documentObject = createDocument({ enabled: "false" });
        const fetchFunction = vi.fn();
        const tracker = createSessionActivityTracker({ documentObject, fetchFunction });

        expect(tracker.attach()).toBe(false);
        expect(documentObject.listenerCount()).toBe(0);
        expect(fetchFunction).not.toHaveBeenCalled();
    });

    it("starts one heartbeat after activity and sends CSRF credentials", async () => {
        const documentObject = createDocument();
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true });
        const tracker = createSessionActivityTracker({
            documentObject,
            fetchFunction,
            heartbeatIntervalMs: 1000,
        });

        expect(tracker.attach()).toBe(true);
        expect(fetchFunction).not.toHaveBeenCalled();

        documentObject.dispatch("click");
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        expect(fetchFunction).toHaveBeenCalledWith("/session/activity/", {
            method: "POST",
            credentials: "same-origin",
            headers: { "X-CSRFToken": "test-token" },
        });

        documentObject.dispatch("click");
        vi.advanceTimersByTime(1000);
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(2));
    });

    it("does not keep an abandoned tab alive after the first heartbeat", async () => {
        const documentObject = createDocument();
        const fetchFunction = vi.fn().mockResolvedValue({ ok: true });
        const tracker = createSessionActivityTracker({
            documentObject,
            fetchFunction,
            heartbeatIntervalMs: 1000,
        });

        tracker.attach();
        documentObject.dispatch("click");
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        vi.advanceTimersByTime(2000);

        expect(fetchFunction).toHaveBeenCalledTimes(1);
    });

    it("stops after the server rejects the heartbeat", async () => {
        const documentObject = createDocument();
        const fetchFunction = vi.fn().mockResolvedValue({ ok: false, status: 401 });
        const tracker = createSessionActivityTracker({
            documentObject,
            fetchFunction,
            heartbeatIntervalMs: 1000,
        });

        tracker.attach();
        documentObject.dispatch("scroll");
        await vi.waitFor(() => expect(fetchFunction).toHaveBeenCalledTimes(1));
        vi.advanceTimersByTime(2000);

        expect(fetchFunction).toHaveBeenCalledTimes(1);
    });
});

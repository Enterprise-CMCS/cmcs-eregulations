const DEFAULT_HEARTBEAT_INTERVAL_MS = 60 * 1000;
const ACTIVITY_EVENTS = ["click", "keydown", "mousemove", "scroll", "touchstart"];

function getCookie(name, cookieString = document.cookie) {
    const prefix = `${name}=`;
    return cookieString
        .split(";")
        .map((cookie) => cookie.trim())
        .find((cookie) => cookie.startsWith(prefix))
        ?.slice(prefix.length);
}

export function createSessionActivityTracker({
    documentObject = document,
    fetchFunction = fetch,
    heartbeatIntervalMs = DEFAULT_HEARTBEAT_INTERVAL_MS,
    activityEvents = ACTIVITY_EVENTS,
} = {}) {
    let heartbeatTimer = null;
    let requestInFlight = false;
    let stopped = false;
    let activityPending = false;

    async function sendHeartbeat() {
        if (stopped || requestInFlight || !activityPending) return;

        requestInFlight = true;
        activityPending = false;
        try {
            const response = await fetchFunction(documentObject.body.dataset.sessionActivityUrl, {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "X-CSRFToken": getCookie("csrftoken", documentObject.cookie),
                },
            });
            if (!response.ok) stop();
        } catch {
            stop();
        } finally {
            requestInFlight = false;
        }
    }

    function start() {
        if (stopped || heartbeatTimer !== null) return;
        sendHeartbeat();
        heartbeatTimer = setInterval(sendHeartbeat, heartbeatIntervalMs);
    }

    function stop() {
        stopped = true;
        if (heartbeatTimer !== null) {
            clearInterval(heartbeatTimer);
            heartbeatTimer = null;
        }
    }

    function recordActivity() {
        activityPending = true;
        start();
    }

    function attach() {
        if (documentObject.body.dataset.sessionActivityEnabled !== "true") return false;
        activityEvents.forEach((eventName) => {
            documentObject.addEventListener(eventName, recordActivity, { passive: true });
        });
        return true;
    }

    return { attach, recordActivity, sendHeartbeat, start, stop };
}

export function startSessionActivityTracking(options) {
    const tracker = createSessionActivityTracker(options);
    tracker.attach();
    return tracker;
}

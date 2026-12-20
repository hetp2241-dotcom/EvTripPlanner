/* ============================================================
 * EV Trip Planner - API client with job polling
 * ============================================================ */
(function () {
  "use strict";

  const EVApi = {};

  async function fetchJSON(url, opts) {
    const res = await fetch(url, opts);
    let body = null;
    try { body = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok) {
      const msg = (body && (body.detail || body.message)) || `HTTP ${res.status}`;
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return body;
  }

  EVApi.health = () => fetchJSON("/api/health");

  EVApi.presets = () => fetchJSON("/api/presets");

  EVApi.vehicle = () => fetchJSON("/api/vehicle");

  EVApi.geocode = (q) =>
    fetchJSON(`/api/geocode?q=${encodeURIComponent(q)}`);

  /**
   * Start a simulation and poll until done.
   * onProgress(stage: string, frac: number, elapsedS: number)
   * Resolves with the result payload; rejects with Error (message shown to user).
   */
  EVApi.simulate = function (request, onProgress, pollMs = 1200) {
    return fetchJSON("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    }).then(({ job_id }) => new Promise((resolve, reject) => {
      const started = Date.now();
      const maxMs = 8 * 60 * 1000; // hard client-side cap: 8 minutes

      const poll = async () => {
        let job;
        try {
          job = await fetchJSON(`/api/jobs/${job_id}`);
        } catch (e) {
          if (e.status === 404) {
            reject(new Error("Simulation job not found - the server may have restarted. Please run again."));
          } else {
            reject(new Error("Lost connection to the server: " + e.message));
          }
          return;
        }

        if (job.status === "running" || job.status === "queued") {
          if (onProgress) onProgress(job.stage || "Working", job.progress || 0, (Date.now() - started) / 1000);
          if (Date.now() - started > maxMs) {
            reject(new Error("Simulation timed out after 8 minutes (map services may be very slow right now). Try a preset route."));
            return;
          }
          setTimeout(poll, pollMs);
          return;
        }
        if (job.status === "error") {
          const err = new Error((job.error && job.error.message) || "Simulation failed");
          err.kind = job.error && job.error.kind;
          err.detail = job.error && job.error.detail;
          reject(err);
          return;
        }
        resolve(job.result);
      };
      setTimeout(poll, 400);
    }));
  };

  window.EVApi = EVApi;
})();

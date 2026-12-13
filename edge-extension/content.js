(() => {
  "use strict";

  const core = globalThis.futbinCollectorCore;
  // One request in flight, with a nominal 1 s gap (jittered to 0.85x-1.45x, so
  // 0.85-1.45 s between request starts) - about 0.9 requests/s with no bursts.
  // 4 workers at 0.5 s reached ~8 req/s and got the client rate limited after
  // ~130 requests; keep this at one worker and do not shorten the wait.
  const WORKERS = 1;
  const WAIT_MS = 1000;
  const PACING = `${WORKERS} worker${WORKERS === 1 ? "" : "s"}, ${WAIT_MS} ms apart`;

  const players = new Map();
  let running = false;
  let stopRequested = false;
  let complete = false;
  let source = null;
  let panel;
  let status;

  // Every request in this tab goes through this one clock: listing pages in the
  // loop below and player pages inside mapPool, which is handed the same pacer.
  const pace = core.createPacer(WAIT_MS);

  function missingCount() {
    return [...players.values()].filter((card) => card.ratings === null).length;
  }

  function setStatus(message) {
    status.textContent = message;
  }

  function button(label, action) {
    const element = document.createElement("button");
    element.textContent = label;
    element.type = "button";
    element.style.cssText = "padding:6px;cursor:pointer;";
    element.addEventListener("click", action);
    return element;
  }

  function fileStamp() {
    return new Date().toISOString().replace(/[:.]/g, "-");
  }

  function downloadJson(data, filename) {
    const blob = new Blob([JSON.stringify(data)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function openPanel() {
    if (panel) {
      panel.hidden = !panel.hidden;
      return;
    }
    panel = document.createElement("section");
    panel.style.cssText = "position:fixed;top:15px;right:15px;z-index:2147483647;" +
      "width:340px;padding:14px;background:white;color:#111;border:2px solid #222;" +
      "font:14px sans-serif;box-shadow:0 2px 8px #555;";
    const title = document.createElement("strong");
    title.textContent = "FUTBIN Rating Collector";
    status = document.createElement("p");
    setStatus(`Apply your FUTBIN filters, then click Collect all (${PACING}).`);
    const controls = document.createElement("div");
    controls.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;";
    controls.append(
      button("Collect all", collect),
      button("Stop", () => { stopRequested = true; }),
      button("Save JSON", save),
      button("Custom IDs", () => window.dispatchEvent(new Event("futbin-custom-open"))),
      button("Hide", () => { panel.hidden = true; })
    );
    panel.append(title, status, controls);
    document.documentElement.append(panel);
  }

  async function getDocument(url) {
    const response = await fetch(url, { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
    if (new URL(response.url).origin !== "https://www.futbin.com" ||
        new URL(response.url).pathname !== new URL(url).pathname) {
      throw new Error(`Unexpected redirect for ${url}`);
    }
    if (new URL(url).pathname === "/27/players" &&
        !core.matchesListingPage(response.url, url)) {
      throw new Error(`Listing redirect changed filters or page: ${response.url}`);
    }
    return new DOMParser().parseFromString(await response.text(), "text/html");
  }

  async function readListing() {
    const selected = core.listingUrl(location.href, 1);
    if (source !== null && source !== selected) {
      throw new Error("FUTBIN filters changed; save your data and refresh before collecting a different pool");
    }
    source = selected;

    // Phase 1: walk the filtered listing and queue every card URL.
    const urls = [];
    const seen = new Set();
    let number = 1;
    while (number !== null && !stopRequested) {
      const url = core.listingUrl(source, number);
      setStatus(`Reading listing page ${number}; ${urls.length} cards queued.`);
      await pace();
      const page = core.listing(await getDocument(url), url, number);
      for (const playerUrl of page.urls) {
        const id = core.playerId(playerUrl);
        if (seen.has(id)) continue;
        seen.add(id);
        urls.push(playerUrl);
      }
      number = page.nextPage;
    }
    return urls;
  }

  async function collect() {
    if (running) return;
    running = true;
    stopRequested = false;
    complete = false;
    try {
      const urls = await readListing();
      if (stopRequested) {
        setStatus(`Stopped: ${players.size} cards saved in memory. Click Save JSON.`);
        return;
      }

      // Phase 2: fetch the cards one at a time.
      const pending = urls.filter((playerUrl) => !players.has(core.playerId(playerUrl)));
      let done = 0;
      await core.mapPool(pending, {
        concurrency: WORKERS,
        waitMs: WAIT_MS,
        pace,
        shouldStop: () => stopRequested,
        worker: async (playerUrl) => {
          const id = core.playerId(playerUrl);
          // customPlayer, not player: the listing export must carry club, league,
          // nation and card design, otherwise the optimizer cannot apply chemistry
          // (icons and heroes have no club - customPlayer handles that).
          const card = core.customPlayer(await getDocument(playerUrl), playerUrl);
          players.set(id, card);
          done++;
          setStatus(`Reading cards ${done}/${pending.length}; ${players.size} collected.`);
        },
      });

      complete = !stopRequested;
      setStatus(`${complete ? "Complete" : "Paused"}: ${players.size} cards; ` +
        `${missingCount()} missing ratings. Click Save JSON.`);
    } catch (error) {
      setStatus(`Stopped: ${error.message}. Save collected data; check access before retrying.`);
    } finally {
      running = false;
    }
  }

  function save() {
    if (players.size === 0) {
      setStatus("No cards collected yet.");
      return;
    }
    if (running) {
      setStatus("Stop the current collection before saving.");
      return;
    }
    const result = {
      source,
      savedAt: new Date().toISOString(),
      complete,
      missingRatings: missingCount(),
      players: [...players.values()]
    };
    downloadJson(result, `futbin-ratings-${fileStamp()}.json`);
    setStatus(`Saved ${players.size} cards; ${missingCount()} missing ratings. ` +
      `${complete ? "Listing complete." : "Collection incomplete."}`);
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "open-collector") openPanel();
  });
})();

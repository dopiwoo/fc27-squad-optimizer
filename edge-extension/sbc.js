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

  const collected = new Map();
  let panel;
  let status;
  let running = false;
  let stopRequested = false;
  let complete = false;
  let source = null;
  let currentItems = new Map();

  const pace = core.createPacer(WAIT_MS);

  function button(label, action) {
    const element = document.createElement("button");
    element.type = "button";
    element.textContent = label;
    element.addEventListener("click", action);
    return element;
  }

  function fileStamp() {
    return new Date().toISOString().replace(/[:.]/g, "-");
  }

  function downloadJson(data, filename) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function open() {
    if (panel) {
      panel.hidden = !panel.hidden;
      return;
    }
    panel = document.createElement("section");
    panel.style.cssText = "position:fixed;top:15px;right:15px;z-index:2147483647;" +
      "width:320px;padding:14px;background:white;color:#111;border:2px solid #222;" +
      "font:14px sans-serif;box-shadow:0 2px 8px #555;";
    const title = document.createElement("strong");
    title.textContent = "FUTBIN SBC Player Collector";
    status = document.createElement("p");
    status.textContent = `Click Collect SBC players (${PACING}).`;
    panel.append(title, status, button("Collect SBC players", collect),
      button("Stop", () => { stopRequested = true; }),
      button("Save JSON", save),
      button("Hide", () => { panel.hidden = true; }));
    document.documentElement.append(panel);
  }

  async function getDocument(url) {
    const response = await fetch(url, {
      credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(30000)
    });
    if (!response.ok) throw new Error(`HTTP ${response.status} for ${new URL(url).pathname}`);
    const finalUrl = new URL(response.url);
    if (finalUrl.origin !== location.origin) throw new Error("Unexpected cross-site redirect.");
    return { url: finalUrl, document: new DOMParser().parseFromString(await response.text(), "text/html") };
  }

  async function readSbcPlayers() {
    source = core.sbcUrl(location.href, 1);
    const items = new Map();
    let page = 1;
    while (page !== null && !stopRequested) {
      const url = core.sbcUrl(source, page);
      status.textContent = `Reading SBC page ${page}...`;
      await pace();
      const result = await getDocument(url);
      if (stopRequested) break;
      const actualPage = result.url.searchParams.get("page") || "1";
      if (core.sbcUrl(result.url.href, page) !== url ||
          result.url.searchParams.getAll("page").length > 1 || actualPage !== String(page)) {
        throw new Error(`Unexpected SBC page ${page} redirect.`);
      }
      const listing = core.sbcListing(result.document, url, page);
      for (const item of listing.items) {
        const previous = items.get(item.id);
        if (!previous || item.sbc_item_score < previous.sbc_item_score) {
          items.set(item.id, item);
        }
      }
      page = listing.nextPage;
    }
    if (stopRequested) return null;
    return items;
  }

  async function collect() {
    if (running) return;
    running = true;
    stopRequested = false;
    complete = false;
    try {
      const items = await readSbcPlayers();
      if (items === null) {
        status.textContent = "Stopped. Click Collect SBC players to resume in this tab.";
        return;
      }
      currentItems = items;
      const ids = [...items.keys()];
      for (const id of collected.keys()) {
        if (!items.has(id)) collected.delete(id);
      }
      const pending = ids.filter((id) => !collected.has(id));
      let done = 0;
      status.textContent = `Reading ${pending.length} SBC player card(s) (${PACING})...`;
      await core.mapPool(pending, {
        concurrency: WORKERS,
        waitMs: WAIT_MS,
        pace,
        shouldStop: () => stopRequested,
        worker: async (id) => {
          try {
            const player = await getDocument(`https://www.futbin.com/27/player/${id}/player`);
            const canonical = player.document.querySelector('meta[property="og:url"]');
            if (!canonical || core.playerId(canonical.content) !== id) {
              throw new Error("unexpected page or verification challenge");
            }
            const card = core.customPlayer(player.document, canonical.content);
            if (card.ratings === null) throw new Error("FUTBIN rating matrix is missing.");
            collected.set(id, card);
            done++;
            status.textContent =
              `Read ${done}/${pending.length} queued, ${collected.size}/${ids.length} done...`;
          } catch (error) {
            throw new Error(`${id}: ${error.message}`);
          }
        },
      });
      complete = !stopRequested && collected.size === ids.length;
      status.textContent = complete
        ? `Complete: ${collected.size} SBC players collected. Click Save JSON.`
        : "Stopped. Click Collect SBC players to resume in this tab.";
    } catch (error) {
      status.textContent =
        `Stopped: ${error.message} Fix the issue and click Collect SBC players to retry.`;
    } finally {
      running = false;
    }
  }

  function save() {
    if (running || !complete) {
      status.textContent = "Finish collecting the SBC players before saving.";
      return;
    }
    const ids = [...currentItems.keys()].filter((id) => collected.has(id));
    if (ids.length !== currentItems.size || ids.length !== collected.size) {
      status.textContent = "Collection is incomplete. Click Collect SBC players again.";
      return;
    }
    const players = ids.map((id) => {
      const item = currentItems.get(id);
      return {
        ...collected.get(id),
        sbc_set_id: item.sbc_set_id,
        sbc_item_score: item.sbc_item_score
      };
    });
    downloadJson({
      source: "custom-card-ids",
      sbc_source: source,
      savedAt: new Date().toISOString(),
      complete: true,
      requested_ids: ids,
      players
    }, `futbin-sbc-${fileStamp()}.json`);
    status.textContent = `Saved ${players.length} SBC players.`;
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "open-collector") open();
  });
})();

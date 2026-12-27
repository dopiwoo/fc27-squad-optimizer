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
  let idInput;
  let running = false;
  let stopRequested = false;
  let complete = false;
  let clubItems = 0;
  let source;

  // Every request in this tab goes through this one clock: club listing pages in
  // the loop below and both requests per item inside mapPool, which is handed
  // the same pacer.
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
      "width:340px;padding:14px;background:white;color:#111;border:2px solid #222;" +
      "font:14px sans-serif;box-shadow:0 2px 8px #555;";
    const title = document.createElement("strong");
    title.textContent = "FUTBIN Club Collector";
    status = document.createElement("p");
    status.textContent = `Apply any club filters, then click Collect all (${PACING}) ` +
      `or List IDs for a cheap diff.`;
    idInput = document.createElement("textarea");
    idInput.placeholder = "Club IDs to collect (c...) from data/needed-club-ids.txt";
    idInput.style.cssText = "width:100%;height:54px;margin-top:8px;box-sizing:border-box;";
    panel.append(title, status, idInput, button("Collect all", collect),
      button("List IDs", listIds),
      button("Collect IDs", collectIds),
      button("Stop", () => { stopRequested = true; }),
      button("Save JSON", save), button("Hide", () => { panel.hidden = true; }));
    document.documentElement.append(panel);
  }

  async function getDocument(url, headers = {}) {
    const response = await fetch(url, {
      credentials: "same-origin", cache: "no-store", headers, signal: AbortSignal.timeout(30000)
    });
    if (!response.ok) throw new Error(`HTTP ${response.status} for ${new URL(url).pathname}`);
    const finalUrl = new URL(response.url);
    if (finalUrl.origin !== location.origin) throw new Error("Unexpected cross-site redirect.");
    return { url: finalUrl, document: new DOMParser().parseFromString(await response.text(), "text/html") };
  }

  async function readClubItems() {
    source = core.clubUrl(location.href, 1);
    const filtered = core.clubFiltered(source);

    // Phase 1: read the club listing pages sequentially and queue the items.
    const items = new Map();
    let reportedTotal = null;
    let page = 1;
    while (page !== null && !stopRequested) {
      const url = core.clubUrl(source, page);
      status.textContent = `Reading club page ${page}...`;
      await pace();
      const result = await getDocument(url);
      if (stopRequested) break;
      const actualPage = result.url.searchParams.get("page") || "1";
      if (core.clubUrl(result.url.href, page) !== url ||
          result.url.searchParams.getAll("page").length > 1 || actualPage !== String(page)) {
        throw new Error(`Unexpected club page ${page} redirect.`);
      }
      const listing = core.clubListing(result.document, url, page, { filtered });
      // On a filtered page the heading can still show the whole-club count, so
      // only an unfiltered walk may use it as a completeness check; a filtered
      // walk trusts the rows on the pages it actually read.
      if (!filtered) {
        if (reportedTotal !== null && listing.total !== null &&
            reportedTotal !== listing.total) {
          throw new Error("Club player count changed while reading pages; sync and retry.");
        }
        if (listing.total !== null) reportedTotal = listing.total;
      }
      for (const item of listing.players) {
        if (items.has(item.clubId)) throw new Error(`Duplicate club item ${item.clubId} across pages.`);
        items.set(item.clubId, item);
      }
      page = listing.nextPage;
    }
    if (stopRequested) return null;
    let total;
    if (filtered) {
      total = items.size;
    } else {
      if (reportedTotal === null) throw new Error("Club player count not found.");
      if (items.size !== reportedTotal) {
        throw new Error(`Found ${items.size} club items, but FUTBIN reports ${reportedTotal}.`);
      }
      total = reportedTotal;
    }
    return { items, total };
  }

  async function collect() {
    if (running) return;
    running = true;
    stopRequested = false;
    complete = false;
    try {
      const result = await readClubItems();
      if (result === null) {
        status.textContent = "Stopped. Click Collect all to resume in this tab.";
        return;
      }
      const { items, total } = result;
      for (const clubId of collected.keys()) {
        if (!items.has(clubId)) collected.delete(clubId);
      }
      clubItems = total;

      // Phase 2: read the remaining items one at a time.
      const pending = [...items.values()].filter((item) => !collected.has(item.clubId));
      let processed = 0;
      await core.mapPool(pending, {
        concurrency: WORKERS,
        waitMs: WAIT_MS,
        pace,
        shouldStop: () => stopRequested,
        worker: async (item) => {
          try {
            const spotlight = await getDocument(item.spotlight, { "HX-Request": "true" });
            if (spotlight.url.href !== item.spotlight) throw new Error("Unexpected player-details redirect.");
            const playerUrl = core.clubPlayerLink(spotlight.document, item.clubId);
            await pace();
            const player = await getDocument(playerUrl);
            core.playerId(player.url.href);
            const card = core.customPlayer(player.document, player.url.href);
            if (card.ratings === null) throw new Error("FUTBIN rating matrix is missing.");
            collected.set(item.clubId, card);
            processed++;
            status.textContent =
              `Read ${processed}/${pending.length} queued, ${collected.size}/${total} done...`;
          } catch (error) {
            throw new Error(`${item.name} (${item.clubId}): ${error.message}`);
          }
        },
      });

      complete = !stopRequested && collected.size === total;
      const unique = new Set([...collected.values()].map((card) => card.id)).size;
      status.textContent = complete
        ? `Complete: ${total} club items, ${unique} distinct cards. Click Save JSON.`
        : "Stopped. Click Collect all to resume in this tab.";
    } catch (error) {
      status.textContent = `Stopped: ${error.message} Fix the issue and click Collect all to retry.`;
    } finally {
      running = false;
    }
  }

  async function listIds() {
    if (running) return;
    running = true;
    stopRequested = false;
    try {
      const result = await readClubItems();
      if (result === null) {
        status.textContent = "Stopped. Click List IDs to start again.";
        return;
      }
      const entries = [...result.items.values()].map((item) => ({
        clubId: item.clubId,
        name: item.name,
        spotlight: item.spotlight,
        overall: item.overall,
        position: item.position,
        card_design: item.card_design,
        portrait_id: item.portrait_id,
        revision: item.revision
      }));
      downloadJson({
        source: "custom-card-ids",
        club_source: source,
        club_filtered: core.clubFiltered(source),
        kind: "club-ids",
        savedAt: new Date().toISOString(),
        complete: true,
        total: result.total,
        players: entries
      }, `futbin-club-ids-${fileStamp()}.json`);
      status.textContent = `Saved ${entries.length} club IDs. ` +
        "Move the file to data/ and compare with data/club.json using diff_players.py.";
    } catch (error) {
      status.textContent = `Stopped: ${error.message} ` +
        "Fix the issue and click List IDs to retry.";
    } finally {
      running = false;
    }
  }

  async function collectIds() {
    if (running) return;
    const text = idInput.value.trim();
    const ids = text ? text.split(/[\s,]+/) : [];
    if (!ids.length || ids.some((id) => !/^c[1-9]\d*(?:_\d+)?$/.test(id)) ||
        new Set(ids).size !== ids.length) {
      status.textContent = "Enter unique club IDs (c...) separated by commas or spaces.";
      return;
    }
    running = true;
    stopRequested = false;
    complete = false;
    try {
      source = core.clubUrl(location.href, 1);
      const pending = ids.filter((id) => !collected.has(id));
      let processed = 0;
      await core.mapPool(pending, {
        concurrency: WORKERS,
        waitMs: WAIT_MS,
        pace,
        shouldStop: () => stopRequested,
        worker: async (clubId) => {
          try {
            const spotlightUrl = new URL(
              `/27/playerspotlight/${clubId}`, location.origin).href;
            const spotlight = await getDocument(spotlightUrl, { "HX-Request": "true" });
            if (spotlight.url.href !== spotlightUrl) {
              throw new Error("Unexpected player-details redirect.");
            }
            const playerUrl = core.clubPlayerLink(spotlight.document, clubId);
            await pace();
            const player = await getDocument(playerUrl);
            core.playerId(player.url.href);
            const card = core.customPlayer(player.document, player.url.href);
            if (card.ratings === null) throw new Error("FUTBIN rating matrix is missing.");
            collected.set(clubId, card);
            processed++;
            status.textContent =
              `Read ${processed}/${pending.length} queued, ${collected.size} collected...`;
          } catch (error) {
            throw new Error(`${clubId}: ${error.message}`);
          }
        },
      });

      clubItems = collected.size;
      complete = !stopRequested && processed === pending.length;
      status.textContent = complete
        ? `Complete: ${collected.size} cards collected. Click Save JSON.`
        : "Stopped. Click Collect IDs to resume.";
    } catch (error) {
      status.textContent = `Stopped: ${error.message} ` +
        "Fix the issue and click Collect IDs to retry.";
    } finally {
      running = false;
    }
  }

  function save() {
    if (running || !complete) {
      status.textContent = "Finish collecting the selected club pages before saving.";
      return;
    }
    const cards = new Map();
    for (const card of collected.values()) cards.set(card.id, card);
    const data = {
      source: "custom-card-ids", club_source: source,
      club_filtered: core.clubFiltered(source), club_items: clubItems,
      complete: true, requested_ids: [...cards.keys()], players: [...cards.values()]
    };
    downloadJson(data, `futbin-club-${fileStamp()}.json`);
    status.textContent = `Saved ${cards.size} distinct cards from ${clubItems} club items.`;
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "open-collector") open();
  });
})();

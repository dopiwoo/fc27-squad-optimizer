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
  let panel;
  let status;
  let input;
  let searchInput;
  let searchStatus;
  let searchResults;
  let searchButton;
  let searchSequence = 0;
  let running = false;
  let cards = [];

  function open() {
    if (panel) {
      panel.hidden = !panel.hidden;
      return;
    }
    panel = document.createElement("section");
    panel.style.cssText = "position:fixed;top:15px;left:15px;z-index:2147483647;" +
      "width:360px;padding:14px;background:white;color:#111;border:2px solid #222;" +
      "font:14px sans-serif;box-shadow:0 2px 8px #555;max-height:90vh;overflow-y:auto;";
    const title = document.createElement("strong");
    title.textContent = "Custom FUTBIN cards";
    searchInput = document.createElement("input");
    searchInput.type = "search";
    searchInput.placeholder = "Search player name";
    searchInput.setAttribute("aria-label", "Search player name");
    searchInput.style.cssText = "width:70%;margin-top:8px;box-sizing:border-box;";
    searchButton = document.createElement("button");
    searchButton.type = "button";
    searchButton.textContent = "Search";
    searchButton.addEventListener("click", search);
    searchInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        search();
      }
    });
    searchInput.addEventListener("input", () => {
      searchSequence++;
      searchResults.replaceChildren();
      searchStatus.textContent = "Enter a name and click Search.";
    });
    searchStatus = document.createElement("p");
    searchStatus.textContent = "Enter a name and click Search.";
    searchResults = document.createElement("div");
    searchResults.style.cssText = "max-height:220px;overflow-y:auto;";
    input = document.createElement("textarea");
    input.placeholder = "Card IDs, separated by commas or spaces";
    input.style.cssText = "width:100%;height:100px;margin-top:8px;box-sizing:border-box;";
    status = document.createElement("p");
    status.textContent = "Enter card IDs, then click Collect. " +
      "Evolution IDs include '_' (e.g. 824_257) or start with 'c' (e.g. c92563656).";
    const collectButton = document.createElement("button");
    collectButton.textContent = "Collect";
    collectButton.addEventListener("click", collect);
    const saveButton = document.createElement("button");
    saveButton.textContent = "Save JSON";
    saveButton.addEventListener("click", save);
    const hideButton = document.createElement("button");
    hideButton.textContent = "Hide";
    hideButton.addEventListener("click", () => { panel.hidden = true; });
    panel.append(title, document.createElement("br"), searchInput, searchButton,
      searchStatus, searchResults, input, status, collectButton, saveButton, hideButton);
    document.documentElement.append(panel);
  }

  async function search() {
    if (searchButton.disabled) return;
    const query = searchInput.value.trim();
    if (query.length < 2 || query.length > 80) {
      searchStatus.textContent = "Enter a player name between 2 and 80 characters.";
      return;
    }
    const sequence = ++searchSequence;
    searchButton.disabled = true;
    searchResults.replaceChildren();
    searchStatus.textContent = `Searching FUTBIN for "${query}"...`;
    try {
      const url = new URL("/players/search", location.origin);
      url.searchParams.set("targetPage", "PLAYER_PAGE");
      url.searchParams.set("query", query);
      url.searchParams.set("year", "27");
      url.searchParams.set("evolutions", "false");
      const response = await fetch(url.href, {
        credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(15000)
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const actual = new URL(response.url);
      if (actual.origin !== location.origin || actual.pathname !== url.pathname ||
          [...url.searchParams].some(([key, value]) =>
            actual.searchParams.getAll(key).length !== 1 || actual.searchParams.get(key) !== value)) {
        throw new Error("Unexpected search redirect or verification challenge.");
      }
      const matches = core.searchResults(await response.json());
      if (sequence !== searchSequence) return;
      if (!matches.length) {
        searchStatus.textContent = "No matching FC 27 cards returned. Try another name.";
        return;
      }
      searchStatus.textContent = `${matches.length} result(s). Check the card version before adding.`;
      for (const card of matches) {
        const row = document.createElement("div");
        row.style.cssText = "border-bottom:1px solid #ddd;padding:5px 0;";
        const label = document.createElement("span");
        label.textContent = `${card.name} | ${card.rating || "rating unavailable"} | ` +
          `${card.position || "position unavailable"} | ${card.version || "version unavailable"} | ` +
          `${card.club || "club unavailable"} | ID ${card.id} `;
        const link = document.createElement("a");
        link.href = card.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "View";
        const add = document.createElement("button");
        add.type = "button";
        add.textContent = "Add";
        add.addEventListener("click", () => {
          if (running) {
            searchStatus.textContent = "Wait for collection to finish before adding cards.";
            return;
          }
          try {
            input.value = core.appendCardId(input.value, card.id);
            searchStatus.textContent = `Added ${card.name} (ID ${card.id}).`;
          } catch (error) {
            searchStatus.textContent = error.message;
          }
        });
        row.append(label, link, document.createTextNode(" "), add);
        searchResults.append(row);
      }
    } catch (error) {
      if (sequence === searchSequence) {
        searchStatus.textContent = `Search failed: ${error.message}. Check FUTBIN and try again.`;
      }
    } finally {
      searchButton.disabled = false;
    }
  }

  async function collect() {
    if (running) return;
    const text = input.value.trim();
    const ids = text ? text.split(/[\s,]+/) : [];
    if (!ids.length || ids.some((id) => !core.isCardId(id)) ||
        new Set(ids).size !== ids.length) {
      status.textContent = "Enter unique card IDs separated by commas or spaces " +
        "(evolution IDs like 824_257 or c92563656 are supported).";
      return;
    }
    running = true;
    const cached = new Map(cards.map((card) => [card.id, card]));
    const fetched = new Map();
    try {
      const pending = ids.filter((id) => !cached.has(id));
      let done = 0;
      status.textContent = `Collecting ${pending.length} cards (${PACING})...`;
      await core.mapPool(pending, {
        concurrency: WORKERS,
        waitMs: WAIT_MS,
        worker: async (id) => {
          const response = await fetch(`https://www.futbin.com/27/player/${id}/player`, {
            credentials: "same-origin", cache: "no-store"
          });
          if (!response.ok) throw new Error(`Card ${id}: HTTP ${response.status}`);
          const document = new DOMParser().parseFromString(await response.text(), "text/html");
          const canonical = document.querySelector('meta[property="og:url"]');
          if (!canonical || core.playerId(canonical.content) !== id) {
            throw new Error(`Card ${id}: unexpected page or verification challenge`);
          }
          fetched.set(id, core.customPlayer(document, canonical.content));
          done++;
          status.textContent = `Collected ${done}/${pending.length} (${ids.length} total)...`;
        },
      });
      cards = ids.map((id) => cached.get(id) || fetched.get(id)).filter(Boolean);
      if (cards.length !== ids.length) {
        throw new Error("Some cards were not collected; click Collect to resume.");
      }
      status.textContent = `Collected ${cards.length} cards. Click Save JSON.`;
    } catch (error) {
      cards = ids.map((id) => cached.get(id) || fetched.get(id)).filter(Boolean);
      status.textContent = `Stopped: ${error.message}. Fix the issue and click Collect to resume.`;
    } finally {
      running = false;
    }
  }

  function save() {
    if (running || !cards.length) {
      status.textContent = "Wait for collection to finish before saving.";
      return;
    }
    const ids = input.value.trim().split(/[\s,]+/);
    if (cards.length !== ids.length || cards.some((card, index) => card.id !== ids[index])) {
      status.textContent = "Collection is incomplete or IDs changed. Collect again.";
      return;
    }
    const data = { source: "custom-card-ids", complete: true, requested_ids: ids, players: cards };
    const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `futbin-custom-${new Date().toISOString().replace(/[:.]/g, "-")}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    status.textContent = `Saved ${cards.length} cards.`;
  }

  window.addEventListener("futbin-custom-open", open);
})();
(function (root) {
  "use strict";

  const origin = "https://www.futbin.com";
  // Base cards are numeric ("824"); evolution versions use either the evolution
  // path id ("824_257") or a c-prefixed card id ("c92563656"). These forms appear
  // in player URLs, club rows and Custom IDs.
  const CARD_ID = /^c?[1-9]\d*(?:_\d+)?$/;
  const CLUB_ITEM_ID = /^c[1-9]\d*(?:_\d+)?$/;

  function isCardId(value) {
    return CARD_ID.test(String(value));
  }

  function listingUrl(base, page) {
    const url = new URL(base);
    if (url.origin !== origin || url.pathname !== "/27/players" ||
        url.username || url.password || !Number.isSafeInteger(page) || page < 1) {
      throw new Error("Expected an FC 27 FUTBIN player listing and a valid page number.");
    }
    url.hash = "";
    url.searchParams.delete("page");
    if ([...url.searchParams].length === 0) {
      throw new Error("Apply at least one FUTBIN listing filter before collecting.");
    }
    url.searchParams.sort();
    url.searchParams.set("page", String(page));
    return url.href;
  }

  function matchesListingPage(actualUrl, expectedUrl) {
    const actual = new URL(actualUrl);
    const expected = new URL(expectedUrl);
    const actualPage = actual.searchParams.getAll("page");
    const expectedPage = expected.searchParams.getAll("page");
    if (actualPage.length > 1 || expectedPage.length !== 1) return false;
    const page = actualPage.length ? actualPage[0] : "1";
    return page === expectedPage[0] &&
      listingUrl(actual.href, 1) === listingUrl(expected.href, 1);
  }

  // Club filters (ovr, type, version, ...) are part of the page URL and must be
  // kept on every page; only `page` is rewritten. Query parameters are sorted by
  // key and value so two URLs with the same filters compare equal no matter what
  // order they were written in. Repeated keys (ovr=90plus&ovr=85to89) are kept.
  function clubUrl(base, page) {
    const url = new URL(base);
    const pages = url.searchParams.getAll("page");
    if (url.origin !== origin || url.pathname !== "/27/my-club/club-players" ||
        url.username || url.password || !Number.isSafeInteger(page) || page < 1 ||
        pages.length > 1 || (pages.length === 1 && !/^[1-9]\d*$/.test(pages[0]))) {
      throw new Error("Expected an FC 27 My Club players page and a valid page number.");
    }
    url.hash = "";
    url.searchParams.delete("page");
    if (page > 1) url.searchParams.set("page", String(page));
    const entries = [...url.searchParams].sort(([aKey, aValue], [bKey, bValue]) => {
      if (aKey !== bKey) return aKey < bKey ? -1 : 1;
      return aValue < bValue ? -1 : aValue > bValue ? 1 : 0;
    });
    url.search = "";
    for (const [key, value] of entries) url.searchParams.append(key, value);
    return url.href;
  }

  function clubFiltered(url) {
    return [...new URL(url).searchParams.keys()].some((key) => key !== "page");
  }

  function sbcUrl(base, page) {
    const url = new URL(base);
    const pages = url.searchParams.getAll("page");
    if (url.origin !== origin || url.pathname !== "/27/squad-building-challenges/Players" ||
        url.username || url.password || !Number.isSafeInteger(page) || page < 1 ||
        pages.length > 1 || (pages.length === 1 && !/^[1-9]\d*$/.test(pages[0]))) {
      throw new Error("Expected an FC 27 FUTBIN SBC players page and a valid page number.");
    }
    url.hash = "";
    url.searchParams.delete("page");
    if (page > 1) url.searchParams.set("page", String(page));
    const entries = [...url.searchParams].sort(([aKey, aValue], [bKey, bValue]) => {
      if (aKey !== bKey) return aKey < bKey ? -1 : 1;
      return aValue < bValue ? -1 : aValue > bValue ? 1 : 0;
    });
    url.search = "";
    for (const [key, value] of entries) url.searchParams.append(key, value);
    return url.href;
  }

  function sbcListing(document, base, currentPage) {
    const cards = [...document.querySelectorAll(".sbc-card-wrapper")];
    if (!cards.length) throw new Error(`No SBC players found on page ${currentPage}.`);
    const items = new Map();
    for (const card of cards) {
      const setElement = card.querySelector("[data-sbc-set-id]");
      const sbcSetId = setElement ? setElement.getAttribute("data-sbc-set-id") : "";
      if (!/^[1-9]\d*$/.test(sbcSetId || "")) throw new Error("Invalid SBC set id.");
      const scoreIcon = card.querySelector('img[alt="Item Score"]');
      const scoreText = scoreIcon && scoreIcon.parentElement
        ? scoreIcon.parentElement.textContent.trim() : "";
      const itemScore = sbcItemScore(scoreText);
      for (const reward of card.querySelectorAll(".sbc-rewards-area [data-player-hover-location]")) {
        const path = reward.getAttribute("data-player-hover-location");
        const match = /^\/27\/playerhover\/([^/]+)$/.exec(path || "");
        if (!match || !isCardId(match[1])) throw new Error("Invalid SBC player link.");
        const item = { id: match[1], sbc_set_id: sbcSetId, sbc_item_score: itemScore };
        const previous = items.get(item.id);
        if (!previous || itemScore < previous.sbc_item_score) items.set(item.id, item);
      }
    }
    if (!items.size) throw new Error(`No SBC players found on page ${currentPage}.`);
    const active = [...document.querySelectorAll(".pagination-button.active")];
    const paginationLinks = [...document.querySelectorAll("a.pagination-button[href]")];
    const singlePageWithoutControls = currentPage === 1 && active.length === 0 &&
      paginationLinks.length === 0;
    if (!singlePageWithoutControls &&
        (active.length !== 1 || active[0].textContent.trim() !== String(currentPage))) {
      throw new Error(`SBC pagination did not load page ${currentPage}.`);
    }
    const pages = [];
    for (const link of paginationLinks) {
      const url = new URL(link.getAttribute("href"), base);
      if (url.origin !== origin || url.pathname !== "/27/squad-building-challenges/Players" ||
          url.username || url.password) {
        throw new Error("Unexpected SBC pagination link.");
      }
      const values = url.searchParams.getAll("page");
      const page = values.length ? values[0] : "1";
      if (values.length > 1 || !/^[1-9]\d*$/.test(page) ||
          !Number.isSafeInteger(Number(page))) {
        throw new Error("Invalid SBC pagination link.");
      }
      if (sbcUrl(url.href, 1) !== sbcUrl(base, 1)) {
        throw new Error(`Unexpected SBC pagination link: ${url.href}`);
      }
      pages.push(Number(page));
    }
    const nextPage = pages.includes(currentPage + 1) ? currentPage + 1 : null;
    if (nextPage === null && pages.some((page) => page > currentPage)) {
      throw new Error(`Cannot determine the next SBC page after ${currentPage}.`);
    }
    return { items: [...items.values()], nextPage };
  }

  function sbcItemScore(text) {
    const match = /^(\d+(?:\.\d+)?)\s*([kKmM]?)$/.exec(String(text).trim().replace(/,/g, ""));
    if (!match) throw new Error(`Invalid SBC item score: ${text}`);
    const multiplier = match[2] ? (match[2].toLowerCase() === "k" ? 1000 : 1000000) : 1;
    const value = Math.round(Number(match[1]) * multiplier);
    if (!Number.isSafeInteger(value) || value <= 0) {
      throw new Error(`Invalid SBC item score: ${text}`);
    }
    return value;
  }

  function clubListing(document, base, currentPage, options = {}) {
    const filtered = options.filtered === true;
    // The heading count is a useful check for the whole club, but on a filtered
    // page FUTBIN may keep showing the whole-club count (or drop the heading), so
    // it is optional here and the caller falls back to the rows it actually read.
    const totals = [...document.querySelectorAll("main.myclubpage .bold.standard-font")]
      .map((element) => element.textContent.trim().match(/^Club House Players\s*\((\d+)\)$/i))
      .filter(Boolean);
    if (totals.length > 1) throw new Error("Ambiguous club player count.");
    const total = totals.length ? Number(totals[0][1]) : null;
    if (total !== null && (!Number.isSafeInteger(total) || total < 1)) {
      throw new Error("Club has no players to collect.");
    }
    const rows = [...document.querySelectorAll("tr.player-row")];
    if (!rows.length) {
      throw new Error(filtered ? "No club players match these filters." :
        `No club players found on page ${currentPage}.`);
    }
    const players = rows.map((row) => {
      const links = row.querySelectorAll(".table-player-name[hx-get]");
      if (links.length !== 1) throw new Error("Club player row is missing its details link.");
      const path = links[0].getAttribute("hx-get");
      const match = /^\/27\/playerspotlight\/(c[1-9]\d*(?:_\d+)?)$/.exec(path || "");
      const name = links[0].textContent.trim();
      if (!match || !name) throw new Error("Invalid club player details link.");
      const rating = row.querySelector(".playercard-s-27-rating") ||
        row.querySelector(".playercard-27-rating") ||
        row.querySelector("td.table-rating .rating-square");
      const overallText = rating ? rating.textContent.trim() : "";
      const position = row.querySelector("td.table-pos .table-pos-main span") ||
        row.querySelector(".playercard-27-position");
      const background = row.querySelector("img.playercard-s-27-bg") ||
        row.querySelector("img.playercard-27-bg");
      const backgroundSource = background
        ? `${background.getAttribute("srcset") || ""} ${background.getAttribute("src") || ""}`
        : "";
      const design = backgroundSource.match(/\/cards\/(?:tiny|hd|small)\/([^/?\s]+)\.png/);
      const portraitImage = row.querySelector("img.playercard-s-base-img") ||
        row.querySelector("img.playercard-27-base-img");
      const portraitSource = portraitImage
        ? `${portraitImage.getAttribute("srcset") || ""} ${portraitImage.getAttribute("src") || ""}`
        : "";
      const portrait = portraitSource.match(/\/img\/players\/(\d+)\.png/);
      const revisionElement = row.querySelector(".table-player-revision");
      return {
        clubId: match[1], name, spotlight: new URL(path, origin).href,
        overall: /^\d{1,2}$/.test(overallText) ? Number(overallText) : null,
        position: position ? position.textContent.trim() : null,
        card_design: design ? design[1] : null,
        portrait_id: portrait ? portrait[1] : null,
        revision: revisionElement ? revisionElement.textContent.trim() : null
      };
    });
    const active = [...document.querySelectorAll(".pagination-button.active")];
    const paginationLinks = [...document.querySelectorAll(".pagination-button[href]")];
    const singlePageWithoutControls = currentPage === 1 && active.length === 0 &&
      paginationLinks.length === 0 &&
      (filtered || total === null || rows.length === total);
    if (!singlePageWithoutControls &&
        (active.length !== 1 || active[0].textContent.trim() !== String(currentPage))) {
      throw new Error(`Club pagination did not load page ${currentPage}.`);
    }
    const pages = [];
    for (const link of paginationLinks) {
      const url = new URL(link.getAttribute("href"), base);
      if (url.origin !== origin || url.pathname !== "/27/my-club/club-players" ||
          url.username || url.password) {
        throw new Error("Unexpected club pagination link.");
      }
      const values = url.searchParams.getAll("page");
      const page = values.length ? values[0] : "1";
      if (values.length > 1 || !/^[1-9]\d*$/.test(page) ||
          !Number.isSafeInteger(Number(page))) {
        throw new Error("Invalid club pagination link.");
      }
      pages.push(Number(page));
    }
    const nextPage = pages.includes(currentPage + 1) ? currentPage + 1 : null;
    if (nextPage === null && pages.some((page) => page > currentPage)) {
      throw new Error(`Cannot determine the next club page after ${currentPage}.`);
    }
    return { players, total, nextPage };
  }

  function clubPlayerLink(document, clubId) {
    if (!CLUB_ITEM_ID.test(clubId)) throw new Error("Invalid club player ID.");
    // Club spotlight links use the "c..." item id; some pages link straight to
    // the canonical "/27/player/<id>/..." page instead. Accept either, preferring
    // the club-item link so an evolution row cannot resolve to the base card.
    const clubPath = new RegExp(`^/27/player/${clubId}/[^/]+/?$`);
    const directPath = new RegExp(`^/27/player/${clubId.slice(1)}/[^/]+/?$`);
    const clubLinks = new Set();
    const directLinks = new Set();
    for (const element of document.querySelectorAll("a[href]")) {
      const url = new URL(element.getAttribute("href"), origin);
      if (url.origin !== origin || url.username || url.password) continue;
      if (clubPath.test(url.pathname)) clubLinks.add(url.href);
      else if (directPath.test(url.pathname)) directLinks.add(url.href);
    }
    const links = clubLinks.size ? clubLinks : directLinks;
    if (links.size !== 1) throw new Error(`Could not identify the player page for ${clubId}.`);
    return [...links][0];
  }

  function playerId(url) {
    const parsed = new URL(url, origin);
    const match = parsed.pathname.match(/^\/27\/player\/([^/]+)\/[^/]+\/?$/);
    if (parsed.origin !== origin || !match || !isCardId(match[1])) {
      throw new Error(`Unexpected player URL: ${url}`);
    }
    return match[1];
  }

  function searchResults(data) {
    if (!Array.isArray(data)) throw new Error("Unexpected FUTBIN search response.");
    const cards = new Map();
    for (const item of data) {
      if (!item || typeof item !== "object" || typeof item.location?.url !== "string") {
        throw new Error("Incomplete card in FUTBIN search response.");
      }
      const url = new URL(item.location.url, origin);
      if (url.origin !== origin || url.username || url.password ||
          !/^\/27\/player\//.test(url.pathname)) continue;
      const id = playerId(url.href);
      if (String(item.id) !== id || !isCardId(id) ||
          typeof item.name !== "string" || !item.name.trim()) {
        throw new Error("Invalid card identity in FUTBIN search response.");
      }
      const rating = item.ratingSquare && item.ratingSquare.rating;
      cards.set(id, {
        id, url: url.href, name: item.name.trim(),
        rating: /^\d{1,2}$/.test(String(rating)) ? String(rating) : null,
        position: typeof item.position === "string" && item.position.trim() ? item.position.trim() : null,
        version: typeof item.version === "string" && item.version.trim() ? item.version.trim() : null,
        club: typeof item.clubImage?.fixed?.name === "string" && item.clubImage.fixed.name.trim()
          ? item.clubImage.fixed.name.trim() : null
      });
    }
    return [...cards.values()];
  }

  function appendCardId(text, id) {
    const ids = text.trim() ? text.trim().split(/[\s,]+/) : [];
    if (ids.some((value) => !isCardId(value)) || !isCardId(id)) {
      throw new Error("Fix invalid card IDs before adding a search result.");
    }
    if (ids.includes(id)) throw new Error(`Card ${id} is already in the list.`);
    return ids.concat(id).join(", ");
  }

  // One shared clock for every request in a page. Each call claims the next free
  // slot, so requests leave evenly spaced even when several are queued; the gap
  // is randomised to 0.85x-1.45x the nominal wait so the cadence is not
  // perfectly periodic.
  function createPacer(waitMs) {
    let nextSlot = 0;
    return async function pace() {
      if (waitMs <= 0) return;
      const now = Date.now();
      if (nextSlot < now) nextSlot = now;
      const slot = nextSlot + waitMs * (0.85 + Math.random() * 0.6);
      nextSlot = slot;
      const delay = slot - Date.now();
      if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
    };
  }

  // Run `worker` over `items` with at most `concurrency` requests in flight.
  //
  // The collectors pass concurrency 1 so only one request is ever in flight. The
  // item start is paced by the shared clock, and the clock is also handed to the
  // worker as `pace()` so a worker that needs several requests (the club
  // collector does two per item) can keep every single request in the same even
  // rhythm instead of firing a burst.
  async function mapPool(items, { concurrency, waitMs, worker, shouldStop, pace }) {
    const queue = items.slice();
    const failures = [];
    const stop = () => failures.length > 0 || (shouldStop && shouldStop());
    const paceRequest = pace || createPacer(waitMs);
    async function run() {
      while (!stop() && queue.length) {
        const item = queue.shift();
        await paceRequest();
        if (stop()) return;
        try {
          await worker(item, paceRequest);
        } catch (error) {
          failures.push(error);
        }
      }
    }
    const runners = [];
    for (let i = 0; i < Math.min(concurrency, items.length); i++) runners.push(run());
    await Promise.all(runners);
    if (failures.length) throw failures[0];
  }

  function player(document, url) {
    const id = playerId(url);
    const script = document.querySelector("script[data-futbin-ratings-data-script]");
    const title = document.querySelector('meta[property="og:title"]');
    const position = document.querySelector(".playercard-27-position");
    const overallElement = document.querySelector(".playercard-27-rating");
    const canonical = document.querySelector('meta[property="og:url"]');
    if (!title || !title.content || !position || !position.textContent.trim() ||
        !overallElement || !/^\d{1,2}$/.test(overallElement.textContent.trim()) ||
        !canonical || playerId(canonical.content) !== id) {
      throw new Error(`Player details missing or mismatched for ${url}`);
    }
    const overall = Number(overallElement.textContent.trim());
    if (!script) return {
      id, url, title: title.content, position: position.textContent.trim(), overall,
      ratings: null, ratingError: "FUTBIN rating matrix is absent from this player page"
    };
    const ratings = JSON.parse(script.textContent);
    if (!ratings || !Array.isArray(ratings.ratingsPerChemistry) ||
        ratings.ratingsPerChemistry.length === 0) {
      throw new Error(`Invalid FUTBIN rating matrix for ${url}`);
    }
    return { id, url, title: title.content, position: position.textContent.trim(), overall, ratings };
  }

  function customPlayer(document, url) {
    const card = player(document, url);
    const wrapper = document.querySelector('.player-card-wrapper[data-version-slot="player-card"]');
    if (!wrapper || wrapper.getAttribute("data-id") !== card.id) {
      throw new Error(`Main player card not found for ${url}`);
    }
    const info = wrapper.querySelector(".playercard-27-info-row");
    const background = wrapper.querySelector(".playercard-27-bg");
    const image = document.querySelector('meta[property="og:image"]');
    if (!info || !image || !background) throw new Error(`Card metadata missing for ${url}`);
    function link(selector, kind, required = true) {
      const element = info.querySelector(selector);
      const srcset = element && element.getAttribute("srcset");
      const match = srcset && srcset.match(new RegExp(`/img/${kind}/(?:light/|dark/)?(\\d+)\\.png`));
      const name = element && element.getAttribute("title");
      if (!match || !name) {
        // Icons and Heroes have no club on their card; keep the shape so the
        // optimizer can apply icon/hero chemistry instead of aborting.
        if (!required) return { id: null, name: "No club" };
        throw new Error(`Missing ${kind} metadata for ${url}`);
      }
      return { id: match[1], name };
    }
    const portrait = (image.getAttribute("content") || "").match(/\/img\/players\/(\d+)\.png/);
    const design = (background.getAttribute("srcset") || "").match(/\/img\/cards\/hd\/([^/?]+)\.png/);
    if (!portrait || !design) throw new Error(`Missing portrait or card design for ${url}`);
    return {
      ...card,
      nation: link("img[alt='Nation']", "nation"),
      league: link("img[alt='League']", "league"),
      club: link("img[alt='Club']", "clubs", false),
      portrait_id: portrait[1],
      card_design: design[1]
    };
  }

  function listing(document, url, currentPage) {
    const players = new Map();
    for (const anchor of document.querySelectorAll("a.player-row-playercard[href]")) {
      const link = new URL(anchor.getAttribute("href"), url).href;
      players.set(playerId(link), link);
    }
    if (players.size === 0) {
      throw new Error(`No player cards found on ${url}; check filters or access.`);
    }
    const pageNumbers = [];
    for (const anchor of document.querySelectorAll("a.pagination-button[href]")) {
      const next = new URL(anchor.getAttribute("href"), url);
      if (listingUrl(next.href, 1) !== listingUrl(url, 1)) {
        throw new Error(`Unexpected pagination link: ${next.href}`);
      }
      const pages = next.searchParams.getAll("page");
      if (pages.length > 1 || (pages.length === 1 &&
          (!/^[1-9]\d*$/.test(pages[0]) || !Number.isSafeInteger(Number(pages[0]))))) {
        throw new Error(`Invalid pagination link: ${next.href}`);
      }
      pageNumbers.push(pages.length ? Number(pages[0]) : 1);
    }
    const nextPage = pageNumbers.includes(currentPage + 1) ? currentPage + 1 : null;
    if (nextPage === null && pageNumbers.some((page) => page > currentPage)) {
      throw new Error(`Cannot determine the next page after ${currentPage}.`);
    }
    return { urls: [...players.values()], nextPage };
  }

  const api = { listingUrl, matchesListingPage, clubUrl, clubFiltered, clubListing,
    sbcUrl, sbcListing, clubPlayerLink, playerId, isCardId, searchResults,
    appendCardId, player, customPlayer, listing, createPacer, mapPool };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.futbinCollectorCore = api;
})(globalThis);

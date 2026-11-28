(() => {
  "use strict";
  let panel;
  let status;
  let running = false;

  function slots() {
    const cards = [...document.querySelectorAll('.playercard-field[id^="cardlid"]')];
    if (cards.length !== 11 || cards.some((card) => !card.querySelector(".placeholder-img"))) {
      throw new Error("Open an empty squad: exactly 11 empty starting slots are required.");
    }
    const positions = cards.map((card) =>
      card.querySelector(".position-circle-wrapper.hide-when-dragging .position-circle")?.textContent.trim()
    );
    if (positions.some((position) => !/^(GK|LB|CB|RB|LM|CM|CDM|CAM|RM|LW|RW|ST)$/.test(position)) ||
        positions.filter((position) => position === "GK").length !== 1) {
      throw new Error(`Unexpected slot labels: ${positions.join(", ")}`);
    }
    return positions;
  }

  function selected() {
    const toggle = document.querySelector(".expandable-select-toggle");
    if (!toggle) throw new Error("Formation selector not found.");
    return toggle.textContent.trim();
  }

  async function options() {
    const toggle = document.querySelector(".expandable-select-toggle");
    if (!toggle) throw new Error("Formation selector not found.");
    if (!document.querySelector(".expandable-select-options")) toggle.click();
    for (let attempt = 0; attempt < 30; attempt++) {
      const buttons = [...document.querySelectorAll(".expandable-select-options button")];
      if (buttons.length) return buttons;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new Error("Formation options not found.");
  }

  async function selectFormation(name) {
    const button = (await options()).find((item) => item.textContent.trim() === name);
    if (!button) throw new Error(`Formation not found: ${name}`);
    button.click();
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 100));
      if (selected() === name) return;
    }
    throw new Error(`Timed out selecting ${name}.`);
  }

  async function collect() {
    if (running) return;
    running = true;
    let original;
    try {
      slots();
      original = selected();
      const names = (await options()).map((button) => button.textContent.trim());
      if (new Set(names).size !== names.length) throw new Error("Duplicate formation names.");
      const formations = {};
      for (const name of names) {
        status.textContent = `Reading ${name} (${Object.keys(formations).length + 1}/${names.length})`;
        await selectFormation(name);
        formations[name] = slots();
      }
      await selectFormation(original);
      original = null;
      const data = { source: location.href, savedAt: new Date().toISOString(), formations };
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "futbin-formations.json";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      status.textContent = `Saved ${names.length} formation definitions.`;
    } catch (error) {
      status.textContent = `Stopped: ${error.message}`;
      if (original) {
        try {
          await selectFormation(original);
        } catch (restoreError) {
          status.textContent += ` Could not restore formation: ${restoreError.message}`;
        }
      }
    } finally {
      running = false;
    }
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (message.type !== "open-collector") return;
    if (panel) {
      panel.hidden = !panel.hidden;
      return;
    }
    panel = document.createElement("section");
    panel.style.cssText = "position:fixed;top:15px;right:15px;z-index:2147483647;" +
      "width:340px;padding:14px;background:white;color:#111;border:2px solid #222;" +
      "font:14px sans-serif;box-shadow:0 2px 8px #555;";
    const title = document.createElement("strong");
    title.textContent = "FUTBIN Formation Collector";
    status = document.createElement("p");
    status.textContent = "Use an empty squad. Capture changes the selected formation temporarily.";
    const start = document.createElement("button");
    start.textContent = "Capture formations";
    start.addEventListener("click", collect);
    panel.append(title, status, start);
    document.documentElement.append(panel);
  });
})();
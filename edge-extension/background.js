chrome.action.onClicked.addListener(async (tab) => {
  if (tab.id === undefined) return;
  try {
    await chrome.tabs.sendMessage(tab.id, { type: "open-collector" });
  } catch (error) {
    console.error("Open or refresh a supported FUTBIN FC 27 page first.", error);
  }
});
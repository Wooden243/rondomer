document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey ||
      event.ctrlKey || event.metaKey || event.shiftKey ||
      event.target.closest?.("input, textarea, select, [contenteditable]")) return;
  if (document.querySelector(".note-editor[open]")) return;
  if (!["Escape", "ArrowLeft", "ArrowRight"].includes(event.key)) return;
  const link = document.querySelector(`.vocab-nav[aria-keyshortcuts="${event.key}"]`);
  if (link) {
    event.preventDefault();
    link.click();
  }
});

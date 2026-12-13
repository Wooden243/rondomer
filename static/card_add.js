const dialog = document.querySelector("#add-dialog");
const frame = dialog.querySelector("iframe");
document.querySelector("#open-add").onclick = () => {
  document.querySelector("#add-status").textContent = "";
  frame.src = document.querySelector("#open-add").dataset.url;
  dialog.showModal();
};
frame.addEventListener("load", () => {
  if (!dialog.open || frame.contentWindow.location.href === "about:blank") return;
  const page = frame.contentDocument;
  if (frame.contentWindow.location.pathname === dialog.dataset.card) {
    document.querySelector("#add-status").textContent = page.querySelector(".notice")?.textContent || "";
    dialog.close();
    return;
  }
  page.documentElement.classList.add("add-popup");
  page.addEventListener("keydown", event => {
    if (event.key === "Escape" && !event.isComposing && !event.defaultPrevented) {
      event.preventDefault();
      dialog.close();
    }
  });
});
dialog.addEventListener("close", () => frame.removeAttribute("src"));

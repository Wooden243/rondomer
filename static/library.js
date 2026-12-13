document.querySelectorAll("form[data-confirm]").forEach(form => {
  form.addEventListener("submit", event => {
    if (!confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelectorAll(".rename-trigger").forEach(button => {
  button.onclick = () => {
    const form = document.getElementById(button.getAttribute("aria-controls"));
    form.hidden = !form.hidden;
    if (!form.hidden) form.elements.name.select();
  };
});

const editor = document.querySelector("#word-editor");
if (editor) setupEditor(editor);

function setupEditor(form) {
  const grid = form.querySelector(".word-grid");
  const cards = () => Array.from(grid.children);
  const ids = () => cards().map(card => card.dataset.id);
  const original = ids().join(",");
  const toggle = document.querySelector("#edit-toggle");
  const toolbar = form.querySelector(".edit-tools");
  const bulk = form.querySelector("#delete-selected");
  const checked = () => cards().filter(card => card.querySelector("input").checked);
  function submit(action, words) {
    for (const [name, value] of [["action", action], ["editing", toolbar.hidden ? "0" : "1"], ["original", original], ["layout", ids().join(",")],
                                  ...words.map(id => ["word_id", id])]) {
      const input = document.createElement("input");
      Object.assign(input, {type: "hidden", name, value});
      form.append(input);
    }
    form.submit();
  }
  function remove(items) {
    const label = items.length === 1 ? items[0].querySelector(".wordlink").textContent : items.length + "語";
    const message = form.dataset.scope === "list" ? "をこのリストから外しますか？" :
      "を全てのリストから削除しますか？ この単語の例文・学習記録も削除されます。";
    if (confirm(label + message)) submit("delete", items.map(card => card.dataset.id));
  }
  function finish() {
    if (ids().join(",") !== original) submit("order", ids());
    else if (new URL(location.href).searchParams.has("edit")) location.replace(location.pathname + "#words");
    else setEditing(false);
  }
  function setEditing(on) {
    toolbar.hidden = !on;
    grid.classList.toggle("editing", on);
    toggle.setAttribute("aria-expanded", String(on));
    toggle.textContent = on ? "編集を閉じる" : "リスト内を編集";
    cards().forEach(card => {
      const link = card.querySelector(".wordlink");
      if (on && link.hasAttribute("href")) {
        link.dataset.editUrl = link.getAttribute("href");
        link.removeAttribute("href");
      } else if (!on && link.dataset.editUrl) {
        link.setAttribute("href", link.dataset.editUrl);
        delete link.dataset.editUrl;
      }
      card.tabIndex = on ? 0 : -1;
      card.querySelector(".card-controls").hidden = !on;
      card.querySelector("input").checked = false;
    });
    bulk.disabled = true;
  }
  setEditing(new URL(location.href).searchParams.get("edit") === "1");
  toggle.onclick = () => toolbar.hidden ? setEditing(true) : finish();
  form.querySelector("#save-order").onclick = finish;
  bulk.onclick = () => remove(checked());
  grid.onchange = () => { bulk.disabled = checked().length === 0; };
  grid.onclick = event => {
    const button = event.target.closest(".remove-word");
    if (button) remove([button.closest("li")]);
  };

  function move(card, target) {
    const items = cards();
    const before = items.map(item => item.getBoundingClientRect());
    items.forEach(item => item.getAnimations().forEach(animation => animation.cancel()));
    const forward = items.indexOf(card) < items.indexOf(target);
    grid.insertBefore(card, forward ? target.nextSibling : target);
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    items.forEach((item, i) => {
      if (item === card) return;
      const next = item.getBoundingClientRect();
      const dx = before[i].left - next.left, dy = before[i].top - next.top;
      if (dx || dy) item.animate([{transform: `translate(${dx}px,${dy}px)`}, {transform:"none"}],
                                 {duration:160, easing:"ease-out"});
    });
  }
  let drag, frame, suppressClick = false;
  const stop = () => {
    if (!drag) return;
    cancelAnimationFrame(frame);
    if (drag.active) {
      suppressClick = true;
      setTimeout(() => { suppressClick = false; }, 0);
      drag.card.classList.remove("moving");
      drag.card.style.transform = "";
    }
    drag = null;
  };
  grid.addEventListener("click", e => {
    if (suppressClick) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  grid.ondragstart = e => { if (!toolbar.hidden) e.preventDefault(); };
  grid.onpointerdown = e => {
    const card = e.target.closest("li");
    if (!card || toolbar.hidden || e.button !== 0 || !e.isPrimary) return;
    const box = card.getBoundingClientRect();
    drag = {card, id:e.pointerId, startX:e.clientX, startY:e.clientY, x:e.clientX, y:e.clientY,
            grabX:e.clientX-box.left, grabY:e.clientY-box.top, active:false};
  };
  function renderDrag() {
    if (!drag?.active) return;
    const {card,x,y,grabX,grabY} = drag;
    const edge = 54;
    const speed = y < edge ? -Math.ceil((edge-y)/5) :
                  y > innerHeight-edge ? Math.ceil((y-innerHeight+edge)/5) : 0;
    if (speed) window.scrollBy(0,speed);
    const box = grid.getBoundingClientRect();
    const gx = x-box.left, gy = y-box.top;
    // Hit-test the layout slots, independent of each card's animation.
    const target = cards().find(item => gx >= item.offsetLeft && gx < item.offsetLeft+item.offsetWidth &&
                                        gy >= item.offsetTop && gy < item.offsetTop+item.offsetHeight);
    if (target && target !== card) move(card,target);
    const dx = gx-grabX-card.offsetLeft, dy = gy-grabY-card.offsetTop;
    card.style.transform = `translate(${dx}px,${dy}px)`;
    frame = requestAnimationFrame(renderDrag);
  }
  document.addEventListener("pointermove", e => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.x = e.clientX; drag.y = e.clientY;
    if (!drag.active && Math.hypot(drag.x-drag.startX,drag.y-drag.startY) >= 5) {
      drag.active = true;
      grid.setPointerCapture(e.pointerId);
      drag.card.classList.add("moving");
      renderDrag();
    }
  });
  for (const type of ["pointerup","pointercancel"]) {
    document.addEventListener(type,e => { if (drag?.id === e.pointerId) stop(); });
  }
  window.addEventListener("blur", stop);
  grid.onkeydown = e => {
    if (toolbar.hidden || !e.target.matches("li")) return;
    const step = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-2, ArrowDown:2}[e.key];
    if (!step) return;
    e.preventDefault();
    const card = e.target, target = cards()[cards().indexOf(card) + step];
    if (target) { move(card,target); card.focus(); }
  };
}

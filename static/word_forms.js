for (const picker of document.querySelectorAll(".form-picker")) {
  const lookup = picker.querySelector(".lookup");
  const status = picker.querySelector(".lookup-status");
  const choices = picker.querySelector(".form-choices");
  const field = picker.querySelector("textarea");
  const input = picker.closest("form").elements.word;
  const word = () => (input?.value || picker.dataset.word).trim().toLowerCase();
  const source = picker.querySelector(".dict-source");
  function updateSource(lemma) {
    if (source) source.href = "https://en.wiktionary.org/wiki/" + encodeURIComponent(lemma) + "#English";
  }
  updateSource(word());
  input?.addEventListener("input", () => {
    choices.replaceChildren();
    status.textContent = "";
    updateSource(word());
  });
  function add(group) {
    const manual = field.value.split(/[,、，\n]/).map(s => s.trim().toLowerCase()).filter(Boolean);
    field.value = [...new Set([...manual, ...group.forms])].join(", ");
    updateSource(group.lemma);
    choices.replaceChildren();
    status.textContent = "語形欄に追加しました。不要な形は保存前に消せます。";
  }
  lookup.onclick = async () => {
    const query = word();
    choices.replaceChildren();
    if (!query) { status.textContent = "英単語・連語を先に入力してください。"; return; }
    lookup.disabled = true;
    status.textContent = "語形を検索中…";
    try {
      const url = new URL(picker.dataset.endpoint, location.origin);
      url.searchParams.set("word", query);
      const response = await fetch(url);
      const data = await response.json();
      if (word() !== query) return;
      if (!response.ok) throw Error(data.error || "語形を取得できませんでした。");
      if (data.groups.length === 1) { add(data.groups[0]); return; }
      status.textContent = data.groups.length ? "追加したい品詞を選んでください。" : "候補がありません。手入力できます。";
      const labels = {verb:"動詞", noun:"名詞", adjective:"形容詞", adverb:"副詞"};
      for (const group of data.groups) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "review-btn";
        button.textContent = group.lemma + "（" + (labels[group.pos] || group.pos) + "） " + group.forms.join(", ");
        button.onclick = () => add(group);
        choices.append(button);
      }
    } catch (error) {
      if (word() === query) status.textContent = error.message || "通信できません。手入力できます。";
    } finally { lookup.disabled = false; }
  };
}

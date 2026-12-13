const search = document.querySelector("#saved-search");
const input = search.querySelector("input");
const results = search.querySelector(".search-results");
const statusText = search.querySelector("[role=status]");
let timer, controller;

function display(title, items, examples) {
  if (!items.length) return;
  const heading = document.createElement("h3");
  heading.textContent = title;
  results.append(heading);
  const list = document.createElement("ul");
  for (const item of items) {
    const li = document.createElement("li");
    const link = document.createElement("a");
    link.href = item.url;
    link.textContent = item.word;
    if (examples) {
      const sentence = document.createElement("p");
      sentence.lang = "en";
      sentence.textContent = item.sentence;
      li.append(sentence, document.createTextNode((item.translation || "") + " "), link);
    } else {
      li.append(link, document.createTextNode("　" + (item.meaning || "")));
    }
    list.append(li);
  }
  results.append(list);
}
input.addEventListener("input", () => {
  clearTimeout(timer);
  controller?.abort();
  results.replaceChildren();
  statusText.textContent = "";
  const query = input.value.trim();
  if (!query) return;
  timer = setTimeout(async () => {
    const current = controller = new AbortController();
    statusText.textContent = "検索中…";
    try {
      const url = new URL(search.dataset.url, location.origin);
      url.searchParams.set("q", query);
      const response = await fetch(url, {signal:current.signal});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (current.signal.aborted) return;
      display("単語・連語", data.words, false);
      display("例文", data.examples, true);
      statusText.textContent = results.children.length ? "" : "候補がありません。";
    } catch {
      if (!current.signal.aborted) statusText.textContent = "検索できませんでした。";
    }
  }, 350);
});

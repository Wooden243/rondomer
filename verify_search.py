"""Check bilingual retrieval on the 30 bundled exam words."""
import json
from pathlib import Path
from saved_search import suggest

if __name__ == "__main__":
    groups = json.loads(Path(__file__).with_name("demo_exam_words.json").read_text())
    words = [dict(word=w["word"], meaning=w["meaning"], memo="", forms="\n".join(w["forms"]))
             for group in groups.values() for w in group]
    for query in ("顧客", "お客さん", "customer"):
        top = suggest(query, words, [])["words"][0]["word"]
        print(query, "→", top)
        assert top == "client"

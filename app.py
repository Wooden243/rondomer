import json
import os
import random
import re
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from services import StudyError, deepl_key, fetch_examples, translate, word_pattern, normalize_forms, dictionary_groups


ROOT = Path(__file__).resolve().parent
BANK = json.loads((ROOT / "demo_examples.json").read_text())
STARTER = json.loads((ROOT / "starter_words.json").read_text())
LOCAL_TEXTS = json.loads((ROOT / "demo_translations.json").read_text())
LOCAL_EXAMPLES = {e["source_id"]: e for e in [item["example"] for item in STARTER]
                  + [entry for group in BANK.values() for entry in group]}
EXAM_LISTS = json.loads((ROOT / "exam_words.json").read_text())
DEMO_EXAMS = json.loads((ROOT / "demo_exam_words.json").read_text())
DEMO_INTRO = [
    ("charge", "料金；請求する；充電する", "charges charged charging"),
    ("bright", "明るい；見通しが明るい", "brighter brightest"),
    ("match", "試合；一致する；似合う", "matches matched matching"),
    ("book", "本；予約する", "books booked booking"),
    ("light", "光；明かり；軽い", "lights lighter lightest"),
]
for entries in DEMO_EXAMS.values():
    for entry in entries:
        example = entry["example"]
        LOCAL_EXAMPLES[example["source_id"]] = example
        LOCAL_TEXTS[str(example["source_id"])] = example["translation"]

app = Flask(__name__)
app.config.update(
    DATABASE=os.getenv("WORDSTUDY_DB", str(ROOT / "instance/study.sqlite3")),
    DEMO_DATABASE=str(ROOT / "instance/presentation.sqlite3"),
    SECRET_KEY=secrets.token_hex(32),
    TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
    MAX_CONTENT_LENGTH=65536,
)

# Mount the same views with a separate URL prefix, storage and offline data source.
app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {"/demo": app.wsgi_app})

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
    id INTEGER PRIMARY KEY, word TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS examples (
    id INTEGER PRIMARY KEY, word_id INTEGER NOT NULL REFERENCES words(id),
    sentence TEXT NOT NULL, source_id INTEGER NOT NULL, owner TEXT NOT NULL,
    license TEXT NOT NULL, translation TEXT, engine TEXT,
    UNIQUE(word_id, sentence)
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY, example_id INTEGER NOT NULL REFERENCES examples(id),
    revealed INTEGER NOT NULL DEFAULT 0,
    result TEXT CHECK(result IN ('correct','wrong','skip'))
);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_words (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id),
    word_id INTEGER NOT NULL REFERENCES words(id),
    PRIMARY KEY(playlist_id, word_id)
);
CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY, playlist_id INTEGER REFERENCES playlists(id),
    number INTEGER NOT NULL, finished INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS active_round ON rounds(COALESCE(playlist_id,0)) WHERE finished=0;
CREATE TABLE IF NOT EXISTS round_words (
    round_id INTEGER NOT NULL REFERENCES rounds(id), word_id INTEGER NOT NULL REFERENCES words(id),
    graded_card INTEGER REFERENCES cards(id), PRIMARY KEY(round_id,word_id)
);
CREATE TABLE IF NOT EXISTS word_order (
    scope INTEGER NOT NULL, word_id INTEGER NOT NULL REFERENCES words(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, PRIMARY KEY(scope,word_id)
);
CREATE TRIGGER IF NOT EXISTS clear_member_order AFTER DELETE ON playlist_words BEGIN
    DELETE FROM word_order WHERE scope=OLD.playlist_id AND word_id=OLD.word_id;
END;
CREATE TABLE IF NOT EXISTS installed_sets (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS bookmarks (
    example_id INTEGER PRIMARY KEY REFERENCES examples(id)
);
CREATE INDEX IF NOT EXISTS cards_example ON cards(example_id);
"""
STATS = """
SELECT w.id, w.word, w.meaning, w.memo, w.forms, COUNT(c.id) AS shown,
       COUNT(CASE WHEN c.result='correct' THEN 1 END) AS correct,
       COUNT(CASE WHEN c.result='wrong' THEN 1 END) AS wrong
FROM words w JOIN examples e ON e.word_id=w.id
LEFT JOIN cards c ON c.example_id=e.id AND (c.practice=0 OR c.result IN ('correct','wrong')) GROUP BY w.id ORDER BY w.id
"""


def db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DEMO_DATABASE" if g.get("demo") else "DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.create_function("allows_form", 3, lambda word, forms, sentence:
                             bool(word_pattern(forms or word).search(sentence)), deterministic=True)
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_connection(error):
    if "db" in g:
        g.db.close()


def insert_word(conn, word, examples, meaning="", memo=""):
    cursor = conn.execute("""INSERT INTO words(word,meaning,memo) VALUES (?,?,?)
                             ON CONFLICT(word) DO NOTHING""", (word, meaning, memo))
    if not cursor.rowcount:
        return False
    conn.executemany(
        "INSERT INTO examples(word_id,sentence,source_id,owner,license) VALUES (?,?,?,?,?)",
        [(cursor.lastrowid, e["sentence"], e["source_id"], e["owner"], e["license"]) for e in examples],
    )
    return True


def initialize():
    for demo in (False, True):
        with app.app_context():
            g.demo = demo
            database = app.config["DEMO_DATABASE" if demo else "DATABASE"]
            Path(database).parent.mkdir(parents=True, exist_ok=True)
            initialize_database()


def initialize_database():
    with db() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        word_columns = {r["name"] for r in conn.execute("PRAGMA table_info(words)")}
        for field in ("meaning", "memo", "forms"):
            if field not in word_columns:
                conn.execute(f"ALTER TABLE words ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(cards)")}
        if "playlist_id" not in columns:
            conn.execute("ALTER TABLE cards ADD COLUMN playlist_id INTEGER REFERENCES playlists(id)")
            conn.execute("DROP INDEX IF EXISTS one_open_card")
        if "round_id" not in columns:
            conn.execute("ALTER TABLE cards ADD COLUMN round_id INTEGER REFERENCES rounds(id)")
        if "practice" not in columns:
            conn.execute("ALTER TABLE cards ADD COLUMN practice INTEGER NOT NULL DEFAULT 0")
            conn.execute("DROP INDEX IF EXISTS one_open_per_list")
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_open_per_list
                        ON cards(COALESCE(playlist_id,0)) WHERE result IS NULL AND practice=0""")
        if not any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                   for table in ("installed_sets", "words", "playlists")):
            seed_library(conn, g.demo)
        for card in conn.execute("SELECT id,playlist_id FROM cards WHERE practice=0 AND round_id IS NULL AND result IS NULL").fetchall():
            round_id = open_round(conn, card["playlist_id"])
            conn.execute("UPDATE cards SET round_id=? WHERE id=?", (round_id, card["id"]))


def seed_library(conn, demo):
    if demo:
        lists = {"発表用セット": [
            {"word": word, "meaning": meaning, "forms": [word, *variants.split()], "examples": BANK[word]}
            for word, meaning, variants in DEMO_INTRO], **DEMO_EXAMS}
    else:
        lists = EXAM_LISTS
    for name, entries in lists.items():
        list_id = conn.execute("INSERT INTO playlists(name) VALUES (?)", (name,)).lastrowid
        for entry in entries:
            examples = entry["examples"] if "examples" in entry else [entry["example"]]
            insert_word(conn, entry["word"], examples, entry["meaning"])
            conn.execute("UPDATE words SET forms=? WHERE word=?", ("\n".join(entry["forms"]), entry["word"]))
            conn.execute("INSERT INTO playlist_words SELECT ?,id FROM words WHERE word=?", (list_id, entry["word"]))
    if demo:
        conn.execute("UPDATE words SET memo=? WHERE word='charge'",
                     ("free of charge（無料で）と、車を充電する用法を比べる。",))
        conn.execute("""INSERT INTO bookmarks SELECT e.id FROM examples e
                        JOIN words w ON w.id=e.word_id WHERE w.word='charge'""")
        conn.executemany("UPDATE examples SET translation=?,engine='デモ用の保存訳' WHERE source_id=?",
                         [(text, int(key)) for key, text in LOCAL_TEXTS.items()])
    conn.execute("INSERT INTO installed_sets(name) VALUES ('exam-lists-v1')")


def replace_library(conn, demo):
    for table in ("round_words", "cards", "rounds", "bookmarks", "examples",
                  "word_order", "playlist_words", "playlists", "words", "installed_sets"):
        conn.execute(f"DELETE FROM {table}")
    seed_library(conn, demo)


@app.post("/reset")
def reset_demo():
    if not g.demo:
        abort(404)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        replace_library(conn, True)
    session.pop("demo_list", None)
    return redirect(url_for("library"), 303)


@app.before_request
def local_post():
    g.demo = request.script_root == "/demo"
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if (request.headers.get("Sec-Fetch-Site") == "cross-site"
                or (origin and urlsplit(origin).netloc != request.host)):
            abort(403)


def get_playlist(list_id):
    if list_id is None:
        return None
    row = db().execute("SELECT id, name FROM playlists WHERE id=?", (list_id,)).fetchone()
    if row is None:
        abort(404)
    return row


def words_for_list(conn, list_id):
    if list_id is None:
        return conn.execute(f"""SELECT s.* FROM ({STATS}) s LEFT JOIN word_order o
                                ON o.scope=0 AND o.word_id=s.id
                                ORDER BY o.position IS NULL,o.position,s.id""").fetchall()
    return conn.execute(f"""
        SELECT s.* FROM ({STATS}) s JOIN playlist_words pw ON pw.word_id=s.id
        LEFT JOIN word_order o ON o.scope=pw.playlist_id AND o.word_id=s.id
        WHERE pw.playlist_id=? ORDER BY o.position IS NULL,o.position,s.id
    """, (list_id,)).fetchall()


@app.get("/")
@app.get("/lists/<int:list_id>")
def library(list_id=None):
    playlist = get_playlist(list_id)
    rows = words_for_list(db(), list_id)
    lists = db().execute("""
        SELECT p.id,p.name,COUNT(pw.word_id) AS size FROM playlists p
        LEFT JOIN playlist_words pw ON pw.playlist_id=p.id GROUP BY p.id ORDER BY p.id
    """).fetchall()
    key = "demo_list" if g.demo else "study_list"
    if playlist:
        session[key] = list_id
    selected = next((p for p in lists if p["id"] == session.get(key)), lists[0] if lists else None)
    return render_template("library.html", words=rows, selected=selected, playlists=lists, playlist=playlist,
                           total=sum(r["correct"]+r["wrong"] for r in rows),
                           unseen=sum(r["shown"] == 0 for r in rows), deepl_enabled=not g.demo and bool(deepl_key()))


@app.get("/saved-search")
@app.get("/lists/<int:list_id>/saved-search")
def saved_search(list_id=None):
    from saved_search import suggest

    query = request.args.get("q", "").strip()
    if not query or len(query) > 200:
        return {"words": [], "examples": []}
    get_playlist(list_id)
    scope = "WHERE w.id IN (SELECT word_id FROM playlist_words WHERE playlist_id=?)" if list_id else ""
    params = (list_id,) if list_id else ()
    words = db().execute(f"SELECT w.id,w.word,w.forms,w.meaning,w.memo FROM words w {scope}", params)
    examples = db().execute(f"""SELECT w.id,w.word,e.sentence,e.translation FROM examples e
                                JOIN words w ON w.id=e.word_id {scope}""", params)
    matches = suggest(query, words, examples)
    for rows in matches.values():
        for row in rows:
            row["url"] = url_for("vocabulary", list_id=list_id, word_id=row["id"])
    return matches


@app.post("/lists")
def create_playlist():
    name = request.form.get("name", "").strip()
    if not 1 <= len(name) <= 60:
        flash("リスト名は1〜60文字で入力してください。")
        return redirect(url_for("library"), 303)
    with db() as conn:
        created = conn.execute("INSERT INTO playlists(name) VALUES (?) ON CONFLICT DO NOTHING", (name,))
        playlist = conn.execute("SELECT id FROM playlists WHERE name=?", (name,)).fetchone()
    if not created.rowcount:
        flash("同じ名前のリストを開きました。")
    return redirect(url_for("library", list_id=playlist["id"]), 303)


@app.post("/lists/<int:list_id>/rename")
def rename_playlist(list_id):
    get_playlist(list_id)
    name = request.form.get("name", "").strip()
    if not 1 <= len(name) <= 60:
        flash("リスト名は1〜60文字で入力してください。")
    else:
        try:
            with db() as conn:
                conn.execute("UPDATE playlists SET name=? WHERE id=?", (name, list_id))
            flash("リスト名を保存しました。")
        except sqlite3.IntegrityError:
            flash("この名前は別のリストで使われています。")
    return redirect(url_for("library", list_id=list_id), 303)


@app.get("/add")
def add_word():
    card_id = request.args.get("card_id", type=int)
    list_id, back = word_context(request.args.get("list_id", type=int), card_id, adding=True)
    mode = request.args.get("mode", "")
    if mode == "new" or card_id is not None:
        action = url_for("register", card_id=card_id) if card_id else url_for("register", list_id=list_id)
        return new_word_form({}, action, back)
    lists = db().execute("SELECT id,name FROM playlists ORDER BY id").fetchall()
    source = request.args.get("source", type=int)
    options = []
    if mode == "existing":
        get_playlist(source)
        options = words_for_list(db(), source)
        if list_id:
            members = {r["word_id"] for r in db().execute("SELECT word_id FROM playlist_words WHERE playlist_id=?", (list_id,))}
            options = [r for r in options if r["id"] not in members]
    return render_template("add_word.html", mode=mode, card_id=card_id, list_id=list_id, back=back,
                           lists=lists, source=source, options=options)


@app.post("/members")
@app.post("/lists/<int:list_id>/members")
def add_members(list_id=None):
    card_id = request.form.get("card_id", type=int)
    if card_id:
        abort(400)
    list_id = list_id or request.form.get("destination", type=int)
    if list_id is None:
        abort(400)
    playlist = get_playlist(list_id)
    selected = request.form.getlist("word_id", type=int)
    if not selected:
        flash("追加する単語を選んでください。")
        return redirect(url_for("add_word", list_id=list_id, card_id=card_id, mode="existing"), 303)
    with db() as conn:
        for word_id in selected:
            conn.execute("""INSERT OR IGNORE INTO playlist_words(playlist_id,word_id)
                            SELECT ?,id FROM words WHERE id=?""", (list_id, word_id))
    flash(f"選んだ単語を「{playlist['name']}」に追加しました。")
    return redirect(url_for("card", card_id=card_id) if card_id else url_for("library", list_id=list_id), 303)


@app.post("/lists/<int:list_id>/members/<int:word_id>/remove")
def remove_member(list_id, word_id):
    return change_words(list_id, [word_id])


@app.post("/word-edit")
@app.post("/lists/<int:list_id>/word-edit")
def edit_collection(list_id=None):
    try:
        ids = [int(value) for value in request.form.getlist("word_id")]
    except ValueError:
        abort(400)
    return change_words(list_id, ids)


def change_words(list_id, ids):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        get_playlist(list_id)
        current = [row["id"] for row in words_for_list(conn, list_id)]
        selected = set(ids)
        if not ids or len(selected) != len(ids) or not selected.issubset(current):
            abort(409)
        action = request.form.get("action", "delete")
        if action == "order":
            if selected != set(current) or request.form.get("original") != ",".join(map(str, current)):
                abort(409)
            conn.executemany("""INSERT OR REPLACE INTO word_order(scope,word_id,position)
                                VALUES (?,?,?)""", [(list_id or 0, wid, i) for i,wid in enumerate(ids)])
        elif action == "delete":
            layout = request.form.get("layout")
            if layout and layout != request.form.get("original"):
                ordered = layout.split(",")
                if (request.form.get("original") != ",".join(map(str, current))
                        or sorted(ordered) != sorted(map(str, current))):
                    abort(409)
                conn.executemany("INSERT OR REPLACE INTO word_order VALUES (?,?,?)",
                                 [(list_id or 0, wid, i) for i, wid in enumerate(ordered)])
            for wid in ids:
                if list_id is None:
                    delete_word(conn, wid)
                else:
                    remove_membership(conn, list_id, wid)
            for row in conn.execute("SELECT id FROM rounds WHERE finished=0").fetchall():
                finish_if_complete(conn, row["id"])
        else:
            abort(400)
    if action == "delete" and request.form.get("editing") == "1":
        return redirect(url_for("library", list_id=list_id, edit=1, _anchor="words"), 303)
    return redirect(url_for("library", list_id=list_id), 303)


def remove_membership(conn, list_id, word_id):
    conn.execute("DELETE FROM playlist_words WHERE playlist_id=? AND word_id=?", (list_id, word_id))
    conn.execute("""UPDATE cards SET result='skip' WHERE playlist_id=? AND result IS NULL
                    AND example_id IN (SELECT id FROM examples WHERE word_id=?)""", (list_id, word_id))
    conn.execute("""DELETE FROM round_words WHERE word_id=? AND graded_card IS NULL AND round_id IN
                    (SELECT id FROM rounds WHERE playlist_id=? AND finished=0)""", (word_id, list_id))


def delete_word(conn, word_id):
    conn.execute("DELETE FROM round_words WHERE word_id=?", (word_id,))
    for table in ("bookmarks", "cards"):
        conn.execute(f"DELETE FROM {table} WHERE example_id IN (SELECT id FROM examples WHERE word_id=?)", (word_id,))
    conn.execute("DELETE FROM playlist_words WHERE word_id=?", (word_id,))
    conn.execute("DELETE FROM examples WHERE word_id=?", (word_id,))
    conn.execute("DELETE FROM words WHERE id=?", (word_id,))


@app.post("/lists/<int:list_id>/delete")
def delete_playlist(list_id):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        get_playlist(list_id)
        conn.execute("""UPDATE cards SET result=COALESCE(result,'skip'), playlist_id=NULL,round_id=NULL
                        WHERE playlist_id=?""", (list_id,))
        conn.execute("DELETE FROM round_words WHERE round_id IN (SELECT id FROM rounds WHERE playlist_id=?)", (list_id,))
        conn.execute("DELETE FROM rounds WHERE playlist_id=?", (list_id,))
        conn.execute("DELETE FROM playlist_words WHERE playlist_id=?", (list_id,))
        conn.execute("DELETE FROM playlists WHERE id=?", (list_id,))
    return redirect(url_for("library"), 303)


def word_context(list_id, card_id, *, adding=False):
    if card_id is None:
        get_playlist(list_id)
        return list_id, url_for("library", list_id=list_id)
    row = get_card(card_id)
    if not adding and not row["revealed"]:
        abort(409)
    return row["playlist_id"], url_for("card", card_id=card_id)


def submitted_forms(word, previous=""):
    return "\n".join(normalize_forms(request.form.get("forms", previous), word))


@app.get("/dictionary/forms")
def lookup_forms():
    word = request.args.get("word", "").strip().lower()
    if not re.fullmatch(r"[a-z]+(?:[ '-][a-z]+)*", word) or len(word) > 100:
        return {"error": "先に英単語・連語を入力してください。"}, 400
    if g.demo:
        samples = {"charge": ("verb", "charges charged charging"), "bright": ("adjective", "brighter brightest"),
                   "match": ("verb", "matches matched matching"), "eat": ("verb", "eats ate eaten eating"),
                   "plea": ("noun", "pleas")}
        local = {lemma: (pos, [lemma, *variants.split()]) for lemma, (pos, variants) in samples.items()}
        for lemma, _, variants in DEMO_INTRO:
            local.setdefault(lemma, ("登録語形", [lemma, *variants.split()]))
        for entries in DEMO_EXAMS.values():
            for entry in entries:
                local[entry["word"]] = ("登録語形", entry["forms"])
        groups = [{"lemma": lemma, "pos": pos, "forms": forms}
                  for lemma, (pos, forms) in local.items() if word in forms]
    else:
        try:
            groups = dictionary_groups(word)
        except StudyError as exc:
            return {"error": str(exc)}, 503
    return {"groups": groups}


def form_notes():
    meaning = request.form.get("meaning", "").strip()
    memo = request.form.get("memo", "").strip()
    if len(meaning) > 1000 or len(memo) > 4000:
        raise StudyError("意味は1,000文字、備考は4,000文字まで入力できます。")
    return meaning, memo


def new_word_form(item, action, back):
    lists = db().execute("SELECT id,name FROM playlists ORDER BY id").fetchall()
    return render_template("word_form.html", new=True, item=item, action=action, back=back,
                           lists=lists, selected_lists=request.form.getlist("destination", type=int))


@app.post("/words")
@app.post("/lists/<int:list_id>/words")
@app.post("/cards/<int:card_id>/words")
def register(list_id=None, card_id=None):
    list_id, back = word_context(list_id, card_id, adding=True)
    word = " ".join(request.form.get("word", "").lower().replace("’", "'").split())
    try:
        if len(word) > 100 or not re.fullmatch(r"[a-z]+(?:[ '-][a-z]+)*", word):
            raise StudyError("英単語または連語を、半角英字とスペースで入力してください（100文字まで）。")
        meaning, memo = form_notes()
        forms = submitted_forms(word)
        pattern = word_pattern(forms)
        exists = db().execute("SELECT 1 FROM words WHERE word=?", (word,)).fetchone()
        if exists and card_id:
            raise StudyError(f"{word} は登録済みです。")
        examples = []
        if not exists:
            if g.demo:
                examples = [e for e in LOCAL_EXAMPLES.values() if pattern.search(e["sentence"])]
                if not examples:
                    raise StudyError("デモ用の例文にこの表現がありません。book、light、family などで試せます。")
            else:
                examples = [e for e in BANK.get(word, []) if pattern.search(e["sentence"])] or fetch_examples(forms)
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            destinations = set(request.form.getlist("destination"))
            for dest in destinations:
                if not dest.isascii() or not dest.isdigit() or not conn.execute(
                    "SELECT 1 FROM playlists WHERE id=?", (dest,)
                ).fetchone():
                    raise StudyError("追加先のリストを選び直してください。")
            added = insert_word(conn, word, examples, meaning, memo) if examples else False
            item = conn.execute("SELECT id,word,meaning,memo,forms FROM words WHERE word=?", (word,)).fetchone()
            word_id = item["id"]
            if added:
                conn.execute("UPDATE words SET forms=? WHERE id=?", (forms, word_id))
            if card_id and not added:
                raise StudyError(f"{word} は登録済みです。")
            for dest in destinations:
                conn.execute("INSERT OR IGNORE INTO playlist_words VALUES (?,?)", (dest, word_id))
                conn.execute("""INSERT OR REPLACE INTO word_order(scope,word_id,position)
                                SELECT ?,?,COALESCE(MIN(position),0)-1 FROM word_order WHERE scope=?""",
                             (dest, word_id, dest))
        if not added and not meaning and not memo and forms == word:
            flash(f"{word} は登録済みです。")
            return redirect(back, 303)
        if not added:
            draft = dict(item)
            draft["forms"] = "\n".join(dict.fromkeys((item["forms"] or word).splitlines() + forms.splitlines()))
            for field, value in (("meaning", meaning), ("memo", memo)):
                if value and value not in draft[field].splitlines() and value != draft[field]:
                    draft[field] = "\n".join(filter(None, (draft[field], value)))
            flash(f"{word} は登録済みです。入力内容を確認し、「変更を保存」を押してください。")
            action = url_for("edit_word", word_id=word_id, list_id=list_id if card_id is None else None,
                             card_id=card_id)
            return render_template("word_form.html", new=False, item=draft, action=action, back=back)
        flash(f"{word} を登録しました。")
    except StudyError as error:
        flash(str(error))
        return new_word_form(request.form, request.script_root + request.path, back), 422
    return redirect(back, 303)


@app.route("/words/<int:word_id>/edit", methods=["GET", "POST"])
def edit_word(word_id):
    list_id = request.args.get("list_id", type=int)
    card_id = request.args.get("card_id", type=int)
    _, back = word_context(list_id, card_id)
    row = db().execute("SELECT id,word,meaning,memo,forms FROM words WHERE id=?", (word_id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        try:
            meaning, memo = form_notes()
            forms = submitted_forms(row["word"], row["forms"])
        except StudyError as error:
            flash(str(error))
            item = dict(row, forms=request.form.get("forms", row["forms"]), meaning=request.form.get("meaning", ""), memo=request.form.get("memo", ""))
            return render_template("word_form.html", new=False, item=item, action=request.script_root + request.full_path, back=back), 422
        with db() as conn:
            conn.execute("UPDATE words SET meaning=?,memo=?,forms=? WHERE id=?", (meaning, memo, forms, word_id))
        flash(f"{row['word']} の意味・備考を保存しました。")
        return redirect(back, 303)
    return render_template("word_form.html", new=False, item=row, action=request.full_path, back=back)


def open_round(conn, list_id):
    current = conn.execute("SELECT id FROM rounds WHERE playlist_id IS ? AND finished=0", (list_id,)).fetchone()
    if current:
        return current["id"]
    words = words_for_list(conn, list_id)
    if not words:
        return None
    rid = conn.execute("""INSERT INTO rounds(playlist_id,number)
                          SELECT ?,COALESCE(MAX(number),0)+1 FROM rounds WHERE playlist_id IS ?""",
                       (list_id,list_id)).lastrowid
    conn.executemany("INSERT INTO round_words(round_id,word_id) VALUES (?,?)", [(rid,w["id"]) for w in words])
    return rid


def finish_if_complete(conn, rid):
    conn.execute("""UPDATE rounds SET finished=1 WHERE id=? AND NOT EXISTS
                    (SELECT 1 FROM round_words WHERE round_id=? AND graded_card IS NULL)""", (rid,rid))


@app.get("/rounds/<int:rid>")
def review(rid):
    run = db().execute("SELECT * FROM rounds WHERE id=?", (rid,)).fetchone()
    if run is None:
        abort(404)
    if not run["finished"]:
        return redirect(url_for("library", list_id=run["playlist_id"]),303)
    items = db().execute("""
        SELECT w.word,c.result,e.sentence,c.id AS card_id FROM round_words rw JOIN words w ON w.id=rw.word_id
        LEFT JOIN cards c ON c.id=rw.graded_card LEFT JOIN examples e ON e.id=c.example_id
        WHERE rw.round_id=? ORDER BY CASE c.result WHEN 'wrong' THEN 0 WHEN 'correct' THEN 1 ELSE 2 END,w.word
    """, (rid,)).fetchall()
    correct = sum(r["result"]=="correct" for r in items)
    wrong = sum(r["result"]=="wrong" for r in items)
    return render_template("review.html", run=run, items=items, correct=correct, wrong=wrong,
                           playlist=get_playlist(run["playlist_id"]))


def active_card(conn, list_id):
    return conn.execute("SELECT id FROM cards WHERE playlist_id IS ? AND result IS NULL AND practice=0",
                           (list_id,)).fetchone()


def next_card(conn, list_id, rid):
    if rid is None or conn.execute("SELECT finished FROM rounds WHERE id=?", (rid,)).fetchone()["finished"]:
        return None
    current = active_card(conn, list_id)
    if current:
        return current["id"]
    words = conn.execute(f"""SELECT s.* FROM ({STATS}) s JOIN round_words rw ON rw.word_id=s.id
                             WHERE rw.round_id=? AND rw.graded_card IS NULL""", (rid,)).fetchall()
    if not words:
        return None
    word = random.choice(words)
    try:
        forms = word["forms"] or word["word"]
        if g.demo:
            pattern = word_pattern(forms)
            fresh = [e for e in LOCAL_EXAMPLES.values() if pattern.search(e["sentence"])]
        else:
            fresh = fetch_examples(forms)
    except StudyError:
        fresh = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT finished FROM rounds WHERE id=?", (rid,)).fetchone()["finished"]:
            return None
        current = active_card(conn, list_id)
        if current:
            return current["id"]
        if not conn.execute(
            "SELECT 1 FROM round_words WHERE round_id=? AND word_id=? AND graded_card IS NULL", (rid, word["id"])
        ).fetchone():
            return None
        params = [word["id"]]
        scope = ""
        if fresh:
            conn.executemany("""
                INSERT INTO examples(word_id,sentence,source_id,owner,license) VALUES (?,?,?,?,?)
                ON CONFLICT(word_id,sentence) DO NOTHING
            """, [(word["id"], e["sentence"], e["source_id"], e["owner"], e["license"]) for e in fresh])
            scope = "AND e.sentence IN (" + ",".join("?" for _ in fresh) + ")"
            params.extend(e["sentence"] for e in fresh)
        elif not g.demo:
            flash("新しい例文を取得できなかったため、保存済みの例文から出題します。")
        example = conn.execute(f"""
            SELECT e.id FROM examples e LEFT JOIN cards c ON c.example_id=e.id AND c.practice=0
            JOIN words w ON w.id=e.word_id
            WHERE e.word_id=? AND allows_form(w.word,w.forms,e.sentence) {scope} GROUP BY e.id
            ORDER BY COALESCE(MAX(c.id),0), RANDOM() LIMIT 1
        """, params).fetchone()
        if example is None:
            flash(f"{word['word']} の設定語形に合う例文がありません。語形を編集するか、再度学習を始めてください。")
            return None
        return conn.execute("INSERT INTO cards(example_id,playlist_id,round_id) VALUES (?,?,?)",
                            (example["id"], list_id,rid)).lastrowid


@app.post("/study")
@app.post("/lists/<int:list_id>/study")
def study(list_id=None):
    get_playlist(list_id)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rid = open_round(conn,list_id)
    card_id = next_card(db(), list_id, rid)
    if card_id is None and rid is not None:
        return redirect(url_for("review", rid=rid),303)
    if card_id is None:
        flash("リストに単語を追加すると学習を始められます。")
        return redirect(url_for("library", list_id=list_id), 303)
    return redirect(url_for("card", card_id=card_id), 303)


def get_card(card_id):
    row = db().execute("""
        SELECT c.round_id,c.practice, EXISTS(SELECT 1 FROM bookmarks WHERE example_id=e.id) AS bookmarked,
               c.id AS card_id,c.revealed,c.result,c.playlist_id,e.*,w.word,w.meaning,w.memo,w.forms
        FROM cards c JOIN examples e ON e.id=c.example_id JOIN words w ON w.id=e.word_id
        WHERE c.id=?
    """, (card_id,)).fetchone()
    if row is None:
        abort(404)
    return row


@app.route("/vocabulary", methods=["GET", "POST"])
@app.route("/lists/<int:list_id>/vocabulary", methods=["GET", "POST"])
def vocabulary(list_id=None):
    playlist = get_playlist(list_id)
    words = words_for_list(db(), list_id)
    if not words:
        flash("復習する単語を追加してください。")
        return redirect(url_for("library", list_id=list_id), 303)
    index = min(max(1, request.args.get("page", 1, type=int)), len(words))
    if "word_id" in request.args or request.method == "POST":
        word_id = request.args.get("word_id", type=int)
        index = next((i for i, row in enumerate(words, 1) if row["id"] == word_id), None)
        if index is None:
            abort(404)
    word = words[index - 1]
    error = None
    if request.method == "POST":
        try:
            meaning, memo = form_notes()
            forms = submitted_forms(word["word"], word["forms"])
        except StudyError as exc:
            error = str(exc)
        else:
            with db() as conn:
                conn.execute("UPDATE words SET meaning=?,memo=?,forms=? WHERE id=?", (meaning, memo, forms, word["id"]))
            flash("意味・備考を保存しました。")
            return redirect(url_for("vocabulary", list_id=list_id, word_id=word["id"]), 303)
    saved = db().execute("""SELECT e.id,e.sentence,e.translation FROM examples e
                            JOIN bookmarks b ON b.example_id=e.id
                            WHERE e.word_id=? AND allows_form(?,?,e.sentence) ORDER BY e.id""", (word["id"],word["word"],word["forms"])).fetchall()
    return render_template("vocabulary.html", playlist=playlist, list_id=list_id, word=word,
                           index=index, total=len(words), saved=saved, error=error), 422 if error else 200


@app.get("/bookmarks")
def bookmarks():
    items = db().execute("""
        SELECT e.id,e.sentence,e.translation,w.id AS word_id,w.word,w.meaning,
               allows_form(w.word,w.forms,e.sentence) AS playable
        FROM bookmarks b JOIN examples e ON e.id=b.example_id JOIN words w ON w.id=e.word_id
        ORDER BY w.word,e.id
    """).fetchall()
    if not any(key in request.args for key in ("example", "page", "attempt")) or not items:
        return render_template("bookmark_list.html", items=items, list_id=request.args.get("list_id", type=int))
    index = min(max(1, request.args.get("page", 1, type=int)), len(items))
    if "example" in request.args:
        example_id = request.args.get("example", type=int)
        index = next((i for i, row in enumerate(items, 1) if row["id"] == example_id), 0)
        if not index:
            abort(404)
    attempt = None
    if request.args.get("attempt", type=int):
        attempt = get_card(request.args.get("attempt", type=int))
        if not attempt["practice"]:
            abort(404)
        index = next((i for i, item in enumerate(items, 1) if item["id"] == attempt["id"]), 0)
        if not index:
            return redirect(url_for("bookmarks"), 303)
    return render_template("bookmarks.html", item=items[index-1] if index else None, index=index,
                           total=len(items), attempt=attempt, list_id=request.args.get("list_id", type=int))


@app.post("/cards/<int:card_id>/bookmark")
def save_bookmark(card_id):
    row = get_card(card_id)
    with db() as conn:
        if request.form.get("save") == "1":
            conn.execute("INSERT OR IGNORE INTO bookmarks VALUES (?)", (row["id"],))
        else:
            conn.execute("DELETE FROM bookmarks WHERE example_id=?", (row["id"],))
    side = "question" if request.form.get("side") == "question" else None
    return redirect(url_for("card", card_id=card_id, side=side), 303)


@app.post("/bookmarks/<int:example_id>/practice")
def practice_bookmark(example_id):
    with db() as conn:
        inserted = conn.execute("""INSERT INTO cards(example_id,practice)
                                   SELECT example_id,1 FROM bookmarks WHERE example_id=?""", (example_id,))
        if not inserted.rowcount:
            abort(404)
    if request.form.get("inline"):
        return reveal(inserted.lastrowid)
    return redirect(url_for("card", card_id=inserted.lastrowid), 303)


@app.get("/cards/<int:card_id>")
def card(card_id):
    row = get_card(card_id)
    match = word_pattern(row["forms"] or row["word"]).search(row["sentence"])
    if not match:
        with db() as conn:
            conn.execute("UPDATE cards SET result='skip' WHERE id=? AND result IS NULL", (card_id,))
        flash("この例文は現在の出題語形に一致しません。")
        return redirect(url_for("vocabulary", word_id=row["word_id"]), 303)
    parts = row["sentence"][:match.start()], match.group(), row["sentence"][match.end():]
    answer = row["revealed"] and request.args.get("side") != "question"
    progress = db().execute("""
        SELECT r.number,COUNT(rw.word_id) AS total,COUNT(rw.graded_card) AS graded
        FROM rounds r JOIN round_words rw ON rw.round_id=r.id WHERE r.id=? GROUP BY r.id
    """, (row["round_id"],)).fetchone()
    return render_template("card.html", progress=progress, card=row, parts=parts, answer=answer,
                           playlist=get_playlist(row["playlist_id"]))


@app.post("/cards/<int:card_id>/reveal")
def reveal(card_id):
    row = get_card(card_id)
    if row["result"] is None:
        try:
            refresh = not row["translation"] or (row["engine"] or "").startswith("Argos")
            if refresh:
                if g.demo:
                    text, engine = LOCAL_TEXTS[str(row["source_id"])], "デモ用の保存訳"
                else:
                    text, engine = translate(row["sentence"])
            with db() as conn:
                if refresh:
                    conn.execute("""UPDATE examples SET translation=?, engine=? WHERE id=?
                                    AND (translation IS NULL OR engine LIKE 'Argos%')""",
                                 (text, engine, row["id"]))
                conn.execute("UPDATE cards SET revealed=1 WHERE id=? AND result IS NULL", (card_id,))
        except StudyError as error:
            flash(str(error))
    if row["practice"] and request.form.get("inline"):
        return redirect(url_for("bookmarks", attempt=card_id, list_id=request.form.get("list_id", type=int)), 303)
    return redirect(url_for("card", card_id=card_id), 303)


@app.post("/cards/<int:card_id>/grade")
def grade(card_id):
    result = request.form.get("result")
    if result not in ("correct", "wrong", "skip"):
        abort(400)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = get_card(card_id)
        updated = conn.execute("""UPDATE cards SET result=? WHERE id=? AND result IS NULL
                                  AND (revealed=1 OR ?='skip')""", (result, card_id, result))
        if row["practice"] and request.form.get("inline"):
            return redirect(url_for("bookmarks", attempt=card_id, list_id=request.form.get("list_id", type=int)), 303)
        if row["practice"] or not row["round_id"]:
            return redirect(url_for("card",card_id=card_id),303)
        rid = row["round_id"]
        if updated.rowcount and result in ("correct","wrong"):
            conn.execute("""UPDATE round_words SET graded_card=? WHERE round_id=? AND word_id=?
                            AND graded_card IS NULL""", (card_id,rid,row["word_id"]))
            finish_if_complete(conn,rid)
        elif row["result"] not in ("correct","wrong"):
            return redirect(url_for("card",card_id=card_id),303)
    card_id = next_card(db(),row["playlist_id"],rid)
    if card_id is None:
        return redirect(url_for("review",rid=rid),303)
    return redirect(url_for("card", card_id=card_id), 303)


if __name__ == "__main__":
    initialize()
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5073")), debug=False)

import os
from html import unescape
import re
from functools import lru_cache
from pathlib import Path

import deepl
import requests


MODEL = Path(__file__).parent / "instance/en_ja"


class StudyError(Exception):
    """学習画面に表示する、入力や外部サービスのエラー。"""


def normalize_forms(text, word):
    values = [" ".join(v.lower().replace("’", "'").split()) for v in re.split(r"[,\n、，]", text)]
    forms = list(dict.fromkeys(v for v in values if v)) or [word]
    if any(len(v) > 100 or not re.fullmatch(r"[a-z]+(?:[ '-][a-z]+)*", v) for v in forms):
        raise StudyError("語形は英字で入力し、カンマまたは改行で区切ってください。")
    return forms


@lru_cache(maxsize=512)
def word_pattern(forms):
    alternatives = [r"\s+".join(re.escape(part) for part in form.split()).replace("'", "['’]")
                    for form in sorted(forms.splitlines(), key=len, reverse=True)]
    return re.compile(r"(?<!\w)(?<!\w['’-])(?:" + "|".join(alternatives) + r")(?!\w)(?!['’-]\w)", re.I)


def dictionary_entries(word):
    try:
        response = requests.get("https://freedictionaryapi.com/api/v1/entries/en/" + word, timeout=(3, 6))
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return response.json()["entries"]
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise StudyError("辞書に接続できませんでした。手入力でも語形を追加できます。") from exc


def dictionary_groups(word):
    entries = dictionary_entries(word)
    groups = []
    cache = {word: entries}
    for entry in entries:
        pos = entry["partOfSpeech"]
        lemma = word
        for sense in entry.get("senses", []):
            match = re.fullmatch(r"(?:plural|simple past|past participle|present participle|"
                                 r"third-person singular simple present indicative) of ([a-z'-]+)\.?",
                                 sense.get("definition", ""), re.I)
            if match:
                lemma = match[1].lower()
                break
        if lemma not in cache:
            cache[lemma] = dictionary_entries(lemma)
        forms = [word, lemma]
        ignored = {"archaic", "obsolete", "dialectal", "nonstandard", "rare", "table-tags", "inflection-template"}
        for base in cache[lemma]:
            if base["partOfSpeech"] != pos:
                continue
            for form in base.get("forms", []):
                tags = set(form.get("tags", []))
                value = form["word"].lower()
                if (tags and not tags & ignored and re.fullmatch(r"[a-z]+(?:[ '-][a-z]+)*", value)
                        and value not in forms):
                    forms.append(value)
        group = {"lemma": lemma, "pos": pos, "forms": list(dict.fromkeys(forms))}
        if group not in groups:
            groups.append(group)
    return groups


def fetch_examples(forms):
    try:
        query = " | ".join(f'"{form}"' for form in forms.splitlines())
        pattern = word_pattern(forms)
        response = requests.get(
            "https://api.tatoeba.org/v1/sentences",
            params={"lang": "eng", "q": query, "sort": "random",
                    "limit": 24, "showtrans": "none"},
            timeout=(3, 6),
        )
        response.raise_for_status()
        rows = response.json()["data"]
        examples = []
        seen = set()
        for row in rows:
            sentence = row["text"].strip()
            if (row["lang"] != "eng" or row.get("is_unapproved")
                    or not pattern.search(sentence)
                    or not 3 <= len(sentence.split()) <= 24 or sentence in seen):
                continue
            examples.append({
                "sentence": sentence, "source_id": int(row["id"]),
                "owner": row.get("owner") or "", "license": row["license"],
            })
            seen.add(sentence)
            if len(examples) == 5:
                break
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise StudyError("例文を取得できませんでした。通信を確認して、もう一度お試しください。") from exc
    if not examples:
        raise StudyError("このつづりを含む短い英語例文が見つかりません。単語の形を変えてお試しください。")
    return examples


@lru_cache(maxsize=1)
def local_model():
    import ctranslate2
    import sentencepiece

    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(MODEL / "sentencepiece.model"))
    translator = ctranslate2.Translator(str(MODEL / "model"), device="cpu",
                                        compute_type="int8", intra_threads=2)
    return tokenizer, translator


def deepl_key():
    key = os.getenv("DEEPL_AUTH_KEY", "").strip()
    if key:
        return key
    try:
        return (MODEL.parent / "deepl.key").read_text().strip()
    except FileNotFoundError:
        return ""


def translate(sentence):
    key = deepl_key()
    if key:
        try:
            result = deepl.DeepLClient(key).translate_text(sentence, source_lang="EN", target_lang="JA")
            if result.text.strip():
                return result.text.strip(), "DeepL"
        except deepl.DeepLException as exc:
            raise StudyError("DeepLで翻訳できませんでした。キー・利用上限・接続を確認して再度お試しください。") from exc
        raise StudyError("DeepLから空の訳文が返されました。もう一度お試しください。")
    try:
        response = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": sentence, "langpair": "en|ja"}, timeout=(3, 8),
        )
        if response.status_code == 429:
            raise StudyError("MyMemoryの日次利用上限に達しました。後でもう一度お試しください。")
        response.raise_for_status()
        data = response.json()
        if data.get("quotaFinished") or str(data.get("responseStatus")) == "429":
            raise StudyError("MyMemoryの日次利用上限に達しました。後でもう一度お試しください。")
        if str(data.get("responseStatus")) != "200":
            raise StudyError("MyMemoryでこの英文を翻訳できませんでした。")
        text = unescape(data["responseData"]["translatedText"]).strip()
        if not text:
            raise StudyError("MyMemoryから空の訳文が返されました。")
        return text, "MyMemory"
    except (requests.ConnectionError, requests.Timeout):
        # Keep offline demos usable; the answer identifies its actual engine.
        pass
    except (requests.RequestException, AttributeError, KeyError, ValueError, TypeError) as exc:
        raise StudyError("MyMemoryの応答を読み取れませんでした。もう一度お試しください。") from exc

    try:
        tokenizer, translator = local_model()
        tokens = tokenizer.encode(sentence, out_type=str)
        output = translator.translate_batch([tokens], beam_size=4)[0].hypotheses[0]
        text = tokenizer.decode(output).strip()
        if not text:
            raise ValueError("empty translation")
        return text, "Argos（ローカル機械翻訳）"
    except (RuntimeError, OSError, ImportError, ValueError) as exc:
        raise StudyError("和訳を作成できませんでした。翻訳モデルまたはDeepLの設定をご確認ください。") from exc

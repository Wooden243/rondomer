# Rondomer

例文の中で英単語の意味を考え、機械翻訳を見て自己採点する一人用の単語帳。Windowsのブラウザで http://127.0.0.1:5073/ を開く。

## 起動

設定済みのWSL環境では次のコマンドで起動できる。初回は下の「別環境でのセットアップ」と「保存内容の検索」を参照。

```bash
cd rondomer
.venv/bin/python app.py
```

## デモ

通常版は共通テ対策・一橋対策・慶應対策の各15項目。オンライン出題にはTatoebaを使い、登録した語形を単語単位で照合する。取得できない場合に備え、各項目にオリジナルの初期例文も収録している。

語彙の選定資料は[共通テスト語彙](https://www.haradaeigo.com/kyotsu-test/vocab/)・[熟語](https://www.haradaeigo.com/kyotsu-test/vocab/phrases/)、[一橋の出題年度頻度](https://koritsu-jukeneigo.info/hinshutsu-eitango/public-hitotsubashi-2024-intermediate/)、[慶應の過去問語彙](https://www.eigo-duke.com/tango/keio.html)、Browne・Culligan の [TOEIC Service List](https://www.newgeneralservicelist.com/toeic-service-list)（CC BY-SA 4.0）、[IELTS Academic Reading の語彙分析・表3](https://www.researchgate.net/publication/393412191_Exploring_Lexical_Demands_in_the_IELTS_Reading_Test_A_Corpus-Based_Analysis_on_the_Academic_IELTS)。一部の見出し語は典型的な連語として収録した。収録順は頻度順位を表さない。

登録時の意味と備考はどちらも任意。登録済みの単語名を押すと編集できる。答え合わせでも意味と備考を確認・修正でき、「単語を追加」で学習中のリストに語を追加できる。例文は英単語のつづりで選ぶ。

太字の語の意味を考え、「答えを見る」で英文と参考訳を確認する。「分かった」「間違えた」のどちらかを押すと成績が保存され、次の問題が開く。訳が不自然なときは出典を開くか、「採点せずに見送る」を使える。途中で単語帳に戻った場合は同じ問題から再開する。

リスト右端の ▾ を開き「＋ リストを追加」で旅行英語などのテーマを作成する。リスト名の横の「名前を変更」で後から改名できる。「単語を追加」から「リストから追加」または「新規追加」を選ぶ。登録済みの語をまとめて追加するか、リストの画面から新しい語を登録する。同じ語を複数のリストで使える。成績は単語ごとに共有し、出題対象と途中の問題はリストごとに管理する。「外す」は選んだリストからのみ単語を外す。

各リストは開始時点の単語で一周する。正誤を記録した語はその周から除き、途中で追加した語は次周から出題する。見送った語は未採点として残る。一周の最後に正答率と単語別の結果を表示する。例文をブックマークすると同じ英文をいつでも解き直せる。ブックマーク復習は周回成績と独立している。

各周の未採点語から等確率で1語ずつ抽選する。新しい問題ごとにTatoebaの sentences API を sort=random で検索し、今回の候補内で未出題の文を優先する。取得失敗時のみ保存済み例文を使う。問題の再表示では再検索しない。

## 実装と翻訳

画面とルーティングはFlaskとJinja、単語・例文・学習履歴はSQLite（instance/study.sqlite3）。例文ごとの出典・作者・ライセンスを画面に表示する。初めて答えを開くと、既定では英語例文をMyMemoryの公開APIに送って和訳する。APIキーは不要。取得した訳は保存する。通信不能時はローカルのArgosモデルを使い、答えに実際の翻訳元を表示する。日次上限に達した場合は画面で知らせる。[MyMemoryの利用上限](https://mymemory.translated.net/doc/usagelimits.php)

DeepLを使うには、上記の開発ディレクトリで `.venv/bin/python configure_deepl.py` を実行し、端末の非表示入力に自分のDeepL APIキーを入力する。キーは instance/deepl.key に所有者専用で保存し、再起動せずに読み込む。環境変数 DEEPL_AUTH_KEY があればそちらを優先する。保存済みのArgos訳は次の答え合わせで更新する。手動修正済みの訳、MyMemory訳、DeepL訳は再利用する。DeepLの通信・認証エラーは画面に表示する。

## 別環境でのセットアップ

以下はPython 3.14のWSL Ubuntu向け。設定済みの開発先では再実行不要。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p instance
curl -fL https://argos-net.com/v1/translate-en_ja-1_1.argosmodel -o instance/en-ja.argosmodel
echo '16300cc4eaa85320520cabcf433b63d01be40ef6966251de72043a083408f716  instance/en-ja.argosmodel' | sha256sum -c - && .venv/bin/python -m zipfile -e instance/en-ja.argosmodel instance
.venv/bin/python app.py
```

外部例文は[Tatoeba](https://tatoeba.org/)の[API](https://api.tatoeba.org/)から取得した。英文の表示では学習対象の語を強調している。CC BY 2.0 FRの条件は[ライセンス本文](https://creativecommons.org/licenses/by/2.0/fr/)を参照。ローカル訳は[Argosモデル一覧](https://github.com/argosopentech/argospm-index)の英日モデル1.1、SentencePiece、CTranslate2を使用する。モデルのクレジットは展開後の instance/en_ja/README.md にある。

## 発表用デモと単語の復習

画面右上の「デモ用」で /demo/ に切り替える。発表用セットは charge・bright・match・book・light の5語で、一周のレビューまで短時間で実演できる。TOEIC対策とIELTS対策は各15項目。「リセットする」でデモの3リスト、語義、語形、例文、保存訳、初期ブックマークと学習開始前の状態を復元する。charge には比較用の備考と2件のブックマークを用意している。出題と和訳には同梱した例文・保存訳を使う。book・light・family など、端末内の例文にある語はネット接続なしで追加できる。「デモを終了」で通常版に戻る。デモの成績・リスト・ブックマークは instance/presentation.sqlite3 に独立して保存する。

「単語を復習する」では選択中のリストを1語ずつ送れる。意味と備考の下に、その語でブックマークした全例文を表示する。この閲覧は採点や周回の進捗に影響しない。

## 保存内容の検索

日本語・英語から、選択中の範囲に保存された語句・語義・備考と例文・和訳を検索する。文字一致を優先し、多言語MiniLMの文ベクトルで類似候補を補う。推論はCPU上で行う。モデルの配布元は [Sentence Transformers](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2)（Apache-2.0）。別環境では依存関係のインストール後、次の2ファイルを配置する。

```bash
mkdir -p instance/search_model
base=https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900
curl -fL "$base/tokenizer.json" -o instance/search_model/tokenizer.json
curl -fL "$base/onnx/model_quantized.onnx" -o instance/search_model/model_quantized.onnx
```

## 検索の確認

モデル配置後に `.venv/bin/python verify_search.py` を実行する。デモの試験対策30語に対し「顧客」「お客さん」「customer」でそれぞれ client が先頭になることを確認する。対象はこの3例に限られる。

from getpass import getpass
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def main():
    key = getpass("DeepL APIキー（入力は表示されません）: ").strip()
    if not key:
        print("設定を中止しました。")
        return
    directory = Path(__file__).resolve().parent / "instance"
    directory.mkdir(exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        out.write(key)
    os.replace(out.name, directory / "deepl.key")
    print("キーを保存しました。次の翻訳から有効です。")


if __name__ == "__main__":
    main()

"""只在电脑上准备中文语音组件。已经校验通过的模型可离线复用。"""
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

from fah_audio import CACHE, KWS, KWS_PARTS, Recognizer, VoiceBank, add_runtime

SENSE = "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/"
RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FILES = {
    "model.int8.onnx": (SENSE + "model.int8.onnx",
                        "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "tokens.txt": (SENSE + "tokens.txt",
                   "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"),
    "silero_vad.onnx": (RELEASE + "asr-models/silero_vad.onnx",
                        "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
}
PARTS = {
    "tokens.txt": "72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e",
    KWS_PARTS["encoder"]: "dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d",
    KWS_PARTS["decoder"]: "ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b",
    KWS_PARTS["joiner"]: "f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24",
}


def valid(path, expected):
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == expected


def save(source, path, digest):
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / path.name
        with temp.open("wb") as out:
            shutil.copyfileobj(source, out)
        if not valid(temp, digest):
            raise ValueError("模型校验失败，未替换 " + path.name)
        temp.replace(path)


def fetch(name, url, digest):
    path = CACHE / name
    if not valid(path, digest):
        print("正在下载", name, flush=True)
        with urllib.request.urlopen(url, timeout=90) as source:
            save(source, path, digest)
    return path


def prepare_models():
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FILES.items():
        fetch(name, url, digest)
    folder = CACHE / KWS
    if all(valid(folder / name, digest) for name, digest in PARTS.items()):
        return
    archive = fetch("keyword.tar.bz2", RELEASE + "kws-models/" + KWS + ".tar.bz2",
                    "b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f")
    folder.mkdir(exist_ok=True)
    with tarfile.open(archive, "r:bz2") as package:
        for name, digest in PARTS.items():
            entry = package.getmember(KWS + "/" + name)
            if not entry.isfile():
                raise ValueError(name)
            with package.extractfile(entry) as src:
                save(src, folder / name, digest)


def install(folder, modules):
    add_runtime(folder)
    missing = [package for name, package in modules.items() if importlib.util.find_spec(name) is None]
    if missing:
        subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install",
                        "--target", str(CACHE / folder), "--only-binary=:all:", *missing], check=True)
        importlib.invalidate_caches()


def main():
    prepare_models()
    install("runtime", {"sherpa_onnx": "sherpa-onnx==2.0.4", "numpy": "numpy",
                        "websocket": "websocket-client",
                        "sounddevice": "sounddevice", "av": "av"})
    install("ssh", {"paramiko": "paramiko==5.1.0"})
    import sounddevice
    import paramiko
    Recognizer()
    print("中文识别已就绪，已加载 %d 条语音。" % len(VoiceBank().clips))
    print("双击 fah_voice_test.bat 在电脑上试玩。")


if __name__ == "__main__":
    main()

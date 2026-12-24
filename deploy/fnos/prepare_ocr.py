"""为飞牛原生工作台准备离线识别数据。模型来自 Tesseract 官方仓库。"""

import hashlib
import urllib.request
from pathlib import Path

CHECKSUMS = {
    "chi_sim": "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}


def main():
    target = Path(__file__).resolve().parents[2] / "build" / "native-python311-wheels"
    target.mkdir(parents=True, exist_ok=True)
    for language, digest in CHECKSUMS.items():
        name = language + ".traineddata"
        path = target / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        url = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/" + name
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(7_000_000)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{name} 校验失败，请核对模型版本")
        path.write_bytes(data)


if __name__ == "__main__":
    main()

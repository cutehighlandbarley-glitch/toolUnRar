"""使用统一清单构建桌面便携目录。"""

from pathlib import Path
import sys

root = Path(SPECPATH)
sys.path.insert(0, str(root))
from scripts.windows_inputs import inputs, product_version

name = "toolUnRar-Desktop"
analysis = Analysis([str(root / "toolUnRarDesktop.py")], **inputs(root, desktop=True))
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, [], exclude_binaries=True, contents_directory="_desktop_runtime",
    name=name,
    version=product_version(name),
    icon=str(root / "tool_unrar/web/app-icon.ico"),
    upx=False,
    console=False,
)
portable_package = COLLECT(executable, analysis.binaries, analysis.datas, name=name, upx=False)

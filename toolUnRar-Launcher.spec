"""使用统一清单构建单文件网页启动器。"""

from pathlib import Path
import sys

root = Path(SPECPATH)
sys.path.insert(0, str(root))
from scripts.windows_inputs import inputs, product_version

name = "toolUnRar-Launcher"
analysis = Analysis([str(root / "toolUnRarLauncher.py")], **inputs(root, desktop=False))
archive = PYZ(analysis.pure)
executable = EXE(
    archive, analysis.scripts, analysis.binaries, analysis.datas, [],
    name=name,
    version=product_version(name),
    icon=str(root / "tool_unrar/web/app-icon.ico"),
    upx=False,
    console=True,
)

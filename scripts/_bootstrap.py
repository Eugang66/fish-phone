"""scripts/ 下所有脚本的路径引导。

为什么需要这个文件：
    这个仓库有两层目录结构：
        scripts/
        scripts/wechat_read/
        scripts/notify/

    脚本里写 `sys.path.insert(0, Path(__file__).parent)` 只能找到同目录的模块。
    而 wechat_read/ 下的脚本需要 import scripts/ 里的 send_v12 —— 一行 parent 不够。

    实测踩过：hook_final.py 报
        ModuleNotFoundError: No module named 'send_v12'

用法（放在脚本的 import 区最前面）：

    # 子目录里的脚本（如 wechat_read/xxx.py）
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import _bootstrap   # noqa: F401

    # 平级脚本（scripts/xxx.py）不需要这个文件，本来就在同目录

为什么子目录要自己加那一行：
    因为要先能 import 到 _bootstrap 本身，才能用它的功能。
    顺序不能反。
"""

import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _SCRIPTS_DIR.parent

for _p in (str(_SCRIPTS_DIR), str(_ROOT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

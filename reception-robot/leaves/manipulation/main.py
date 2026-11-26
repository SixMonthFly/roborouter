"""操作叶子进程入口。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from leaves.runner import main  # noqa: E402

if __name__ == "__main__":
    main("manipulation")

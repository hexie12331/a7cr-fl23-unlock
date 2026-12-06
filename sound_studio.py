"""A7CR 快门声音工作室入口。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a7cr_sound.gui import run

if __name__ == "__main__":
    run()

"""启动 HG：python run.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from HG.main import main

if __name__ == "__main__":
    main()

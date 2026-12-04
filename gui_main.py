"""dy 下载器 · 主版（软件界面）入口。

原来的命令行入口是 main.py，没有动；
这个文件是新加的图形界面入口，打包时和 main.py 一起进 cx_Freeze。
"""

from src.gui.app import main

if __name__ == "__main__":
    main()

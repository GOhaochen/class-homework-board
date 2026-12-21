# 安装包构建说明

`full.nsi` / `update.nsi` 是 Windows 安装包与更新包的 NSIS 源码；`portable-update.bat` 是便携版升级脚本。它们默认从项目根目录读取 `.tmp-build/release-payload`（无源码运行目录）并输出到 `dist/`。

构建步骤（Linux + NSIS + Wine，或 Windows）：

1. 准备不含 `.py` 的发布目录 `.tmp-build/release-payload`（`app.pyc`、`homework_board/*.pyc`、`runtime`、文档、启动器、批处理、`scripts` 助手）。可用 Windows 运行时 `python -m compileall -b --invalidation-mode unchecked-hash` 后删除 `.py`。
2. 运行：

```bash
NSISDIR=/path/to/nsis/share/nsis makensis \
  -DPAYLOAD="$PWD/.tmp-build/release-payload" \
  -DOUTDIR="$PWD/dist" \
  -DICON="$PWD/assets/app.ico" \
  -DSTOP_SCRIPT="$PWD/scripts/stop_running_app.ps1" \
  scripts/installer/full.nsi
```

更新包同理替换为 `update.nsi`。

两个安装脚本都不会复制、修改或删除 `data`；更新包还会尝试先关闭正在运行的旧程序，并清理旧版源码以启用 `app.pyc`。安装/卸载会自动保留 `data`。

便携升级包 = `portable-update.bat` + `portable-update-readme.txt`（重命名为 升级说明.txt）+ `payload`（程序文件，不含 data）。

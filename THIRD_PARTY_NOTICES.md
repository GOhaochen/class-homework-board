# 第三方组件与许可证说明

适用于「班级作业板」**1.1.0**（下称“本软件”）。

本软件本身以 **GNU GPL v3.0 或更高版本** 发布，作者 **BD1BWG**（[fire-tnt.cn](https://fire-tnt.cn)）。
发布包内附带了 Python 运行环境以及若干开源第三方组件。这些组件各自保留其原许可证；
本文件列出组件、版本、许可证，并说明许可证原文的位置。

> 本软件作者不对第三方组件的可用性、安全性或合法性作额外担保。各组件的许可证是您使用、
> 再分发本软件发布包时必须遵守的条件。

## 本软件源码与无源码构建

- 本软件以 GPLv3 发布。**完整对应源码**（`app.py`、`homework_board/*.py`、`tests/`、`scripts/` 等）随交付的 `class-homework-board-v1.1.0-src.zip` / `class-homework-board-v1.1.0.bundle` 提供。
- 完整安装包、更新包和便携无源码包中的 Python 程序以 `app.pyc` / `homework_board/*.pyc` 形式提供，**不包含应用 `.py` 源码**，也不包含 `scripts/installer/` 安装器构建脚本和测试。
- `.pyc` 是 Python 编译字节码，**可以被反编译，不是加密，也不是防篡改或保密措施**。它只是减少直接可读的源码文件，不改变 GPLv3 赋予接收者的权利。
- 依据 GPLv3，接收者在获得二进制/无源码发布包时，有权获得对应源码；请通过源码包 / git bundle 获取。若您再分发本软件或修改版本，请同时提供或书面承诺提供对应源码，并保留 `LICENSE`、本文件及 `licenses/` 中的许可证。
- GitHub 公开仓库因当前构建环境无网络/无发布凭据而**尚未发布**，待作者补全后公开；在此之前不存在可访问的 GitHub 仓库链接。源码包 / git bundle 是当前有效的源码获取方式。

## 运行时与依赖

便携运行环境：Python **3.12.10**（Windows amd64 embeddable）。
运行时包列表与版本和 `requirements.txt` 保持一致，实际打包版本如下（1.1.0 未新增第三方运行依赖）：

| 组件 | 版本 | 许可证 | 说明 |
| --- | --- | --- | --- |
| Python | 3.12.10 | PSF-2.0 | 便携运行时；许可证见 `runtime/LICENSE.txt` 与 `licenses/python-LICENSE.txt` |
| Flask | 3.1.3 | BSD-3-Clause | Web 框架 |
| Werkzeug | 3.1.9 | BSD-3-Clause | Flask 依赖 |
| Jinja2 | 3.1.6 | BSD-3-Clause | 页面模板 |
| MarkupSafe | 3.0.4 | BSD-3-Clause | Jinja2 依赖 |
| itsdangerous | 2.2.0 | BSD-3-Clause | Flask 依赖 |
| click | 8.5.1 | BSD-3-Clause | Flask 依赖 |
| blinker | 1.9.0 | MIT | Flask 依赖 |
| Waitress | 3.0.2 | ZPL-2.1 | 本地 HTTP 服务器 |
| pywebview | 6.2.1 | BSD-3-Clause | 独立窗口 |
| bottle | 0.13.5 | MIT | pywebview 依赖 |
| proxy_tools | 0.1.0 | MIT | pywebview 依赖；许可证见 `licenses/proxy_tools-MIT.txt` |
| typing_extensions | 4.16.0 | PSF-2.0 | pywebview 依赖 |
| pythonnet | 3.2.1 | MIT | pywebview 的 Windows 渲染依赖 |
| clr-loader | 0.3.1 | MIT | pythonnet 依赖 |
| cffi | 2.1.1 | MIT | clr-loader 依赖 |
| pycparser | 3.12 | BSD-3-Clause | cffi 依赖 |
| Pillow | 13.0.0 | MIT-CMU / HPND | 生成图片缩略图 |
| segno | 1.6.6 | BSD-3-Clause | 离线生成二维码 |

这些包的许可证原文大多位于：

```text
runtime/Lib/site-packages/<包名>-<版本>.dist-info/licenses/
runtime/Lib/site-packages/<包名>-<版本>.dist-info/LICENSE*
```

Python 的完整许可说明位于 `runtime/LICENSE.txt`，并另存一份在 `licenses/python-LICENSE.txt`。
如果无源码发布包未包含 `runtime/Lib/site-packages` 的完整 `dist-info` 目录，请以源码包 / 对应上游发行版中的许可证原文为准；分发时请保留 `runtime/LICENSE.txt` 与 `licenses/`。

## Windows 启动器

`班级作业板.exe` 是一个原生 Windows 启动器，由 Go 1.23.6 工具链构建。
Go 运行时与标准库以 BSD-3-Clause 许可证发布，许可证原文见 `licenses/go-LICENSE.txt`。
启动器源码位于 `scripts/launcher/main.go`，图标和版本资源位于 `scripts/launcher/app.rc`
及 `scripts/launcher/rsrc_windows_amd64.syso`。1.1.0 启动器会优先运行 `app.py`，找不到时运行 `app.pyc`。

Go 仅用于构建该启动器，不是运行本软件业务功能所必需的运行时依赖。

## 安装包与更新包（NSIS）

- 完整安装包 `班级作业板-Setup-v1.1.0-win64.exe` 与更新包 `班级作业板-更新包-v1.1.0-win64.exe` 使用 **NSIS**（Nullsoft Scriptable Install System）生成。
- NSIS 的脚本、插件、文档等以 zlib/libpng 许可发布（压缩模块另有 bzip2、LZMA/CPL 等许可）；安装包内包含由 NSIS 生成的安装器存根。具体许可文本见 NSIS 发行包中的 `COPYING`，或 <https://nsis.sourceforge.io/License>。
- NSIS 仅是**构建工具**，不随应用运行，也不作为应用运行时依赖；源码包中的 `scripts/installer/full.nsi`、`update.nsi` 为安装器脚本，`portable-update.bat` 为便携版升级脚本。
- 安装/更新/便携升级脚本只替换程序文件（以及快捷方式、开始菜单、当前用户注册表项）；不会修改、覆盖或删除 `data` 数据文件夹。

## Microsoft Edge WebView2

- pywebview 的 Windows 包里带有 Microsoft Edge WebView2 的托管程序集与加载器：
  `Microsoft.Web.WebView2.Core.dll`、`Microsoft.Web.WebView2.WinForms.dll`、`WebView2Loader.dll`。
  这些组件由 Microsoft 以 BSD-3-Clause 风格的 WebView2 SDK 许可证提供；
  许可证和第三方声明见 `licenses/WebView2-LICENSE.txt`、`licenses/WebView2-NOTICE.txt`。
- 本软件 **不打包** Microsoft Edge WebView2 Runtime，它由 Windows 10 22H2 / Microsoft Edge 在系统上提供。
  如果系统没有 WebView2 Runtime，本软件会改用默认浏览器显示白板界面；此时独立窗口和窗口置顶功能不可用。
  完整安装包和便携包同样不包含 WebView2 Runtime；Windows 10 22H2 通常已随 Edge 安装。
- WebView2 的 SDK 许可证文本取自 NuGet 包 `Microsoft.Web.WebView2` 1.0.4402.50 的
  `LICENSE.txt` 与 `NOTICE.txt`；随 pywebview 分发的 DLL 可能来自其他版本，但适用同一类许可条款。
  完整第三方声明请以 Microsoft 交付的文件为准。

## 前端资源与字标

本软件的前端界面（HTML/CSS/JavaScript）、应用图标、**BD1BWG 字标**（`homework_board/static/img/bd1bwg-wordmark.svg`）与配色均为本项目自行编写/绘制，没有使用外部 CDN、第三方图标字体或在线字体。界面中使用的中文字体来自 Windows 系统字体。
`homework_board/static/img/bd1bwg-wordmark-bright.svg` 是同一字标的亮色备份变体，当前版本未在界面中使用。

## 外部网络服务（非捆绑组件）

1.1.0 的天气功能会按需访问以下**外部服务**；它们不是本软件的一部分，不随发布包分发，其可用性、数据与条款由各自运营方决定：

| 服务 | 地址 | 用途 | 说明 |
| --- | --- | --- | --- |
| ipwho.is | <https://ipwho.is/> | 按公网 IP 推断大致城市与经纬度 | 仅在未手动填写天气城市且天气功能被请求时访问；会向该服务发送请求方公网 IP |
| Open-Meteo Geocoding | <https://geocoding-api.open-meteo.com/> | 把手动填写的城市名转换为经纬度 | 仅在手动填写天气城市时访问 |
| Open-Meteo Forecast | <https://api.open-meteo.com/> | 获取当前天气与当日高低温 | 仅在天气缓存过期或手动刷新时访问；发送经纬度 |

- 上述服务无需 API Key；天气功能完全可选，断网或服务不可用时界面静默隐藏天气，不影响作业发布、存储、手机上传等功能。
- Open-Meteo 的数据与 API 使用条款（含免费/非商业使用与署名要求）以其官网为准：<https://open-meteo.com/en/license>。ipwho.is 的使用条款以其官网为准。若将本软件用于商业用途，请自行确认这些外部服务的许可与配额。
- 软件内的“反馈与支持”链接指向 <https://support.fire-tnt.cn/class>，作者字标链接指向 <https://fire-tnt.cn>；它们是外部站点，只有用户主动点击时才会打开浏览器，不属于本软件分发的组件。`https://support.fire-tnt.cn/class` 已于 2026-12-21 实测可访问（HTTP 200）；发布方仍需自行保持该域名的 DNS 与 HTTPS 可用。
- 本软件不包含遥测、广告或自动更新检查；除上述按需天气请求与用户主动点击的外链外，不会主动访问互联网。

## 免责声明

各组件的版权归其各自作者所有。本软件的作者不对第三方组件作任何额外保证。
如某个组件的许可证要求保留版权声明，您在再分发包含该组件的发布包时，
请保留 `runtime/` 内相应的许可证文件、`licenses/` 目录以及本文件；无源码发布包还应随附源码包 / git bundle 或 GPLv3 要求的源码获取方式。

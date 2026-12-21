# 第三方组件与许可证说明

「班级作业板」（下称“本软件”）本身以 **GNU GPL v3.0 或更高版本** 发布，作者 **BD1BWG**。
发布包内附带了 Python 运行环境以及若干开源第三方组件。这些组件各自保留其原许可证；
本文件列出组件、版本、许可证，并说明许可证原文的位置。

> 本软件作者不对第三方组件的可用性、安全性或合法性作额外担保。各组件的许可证是您使用、
> 再分发本软件发布包时必须遵守的条件。

## 运行时与依赖

便携运行环境：Python **3.12.10**（Windows amd64 embeddable）。
运行时包列表与版本和 `requirements.txt` 保持一致，实际打包版本如下：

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

## Windows 启动器

`班级作业板.exe` 是一个原生 Windows 启动器，由 Go 1.23.6 工具链构建。
Go 运行时与标准库以 BSD-3-Clause 许可证发布，许可证原文见 `licenses/go-LICENSE.txt`。
启动器源码位于 `scripts/launcher/main.go`，图标和版本资源位于 `scripts/launcher/app.rc`
及 `scripts/launcher/rsrc_windows_amd64.syso`。

Go 仅用于构建该启动器，不是运行本软件业务功能所必需的运行时依赖。

## Microsoft Edge WebView2

- pywebview 的 Windows 包里带有 Microsoft Edge WebView2 的托管程序集与加载器：
  `Microsoft.Web.WebView2.Core.dll`、`Microsoft.Web.WebView2.WinForms.dll`、`WebView2Loader.dll`。
  这些组件由 Microsoft 以 BSD-3-Clause 风格的 WebView2 SDK 许可证提供；
  许可证和第三方声明见 `licenses/WebView2-LICENSE.txt`、`licenses/WebView2-NOTICE.txt`。
- 本软件 **不打包** Microsoft Edge WebView2 Runtime，它由 Windows 10 22H2 / Microsoft Edge 在系统上提供。
  如果系统没有 WebView2 Runtime，本软件会改用默认浏览器显示白板界面；此时独立窗口和窗口置顶功能不可用。
- WebView2 的 SDK 许可证文本取自 NuGet 包 `Microsoft.Web.WebView2` 1.0.4402.50 的
  `LICENSE.txt` 与 `NOTICE.txt`；随 pywebview 分发的 DLL 可能来自其他版本，但适用同一类许可条款。
  完整第三方声明请以 Microsoft 交付的文件为准。

## 前端资源

本软件的前端界面（HTML/CSS/JavaScript）、图标和配色均为本项目自行编写/绘制，没有使用外部 CDN、
第三方图标字体或在线字体。界面中使用的中文字体来自 Windows 系统字体。

## 免责声明

各组件的版权归其各自作者所有。本软件的作者不对第三方组件作任何额外保证。
如某个组件的许可证要求保留版权声明，您在再分发包含该组件的发布包时，
请保留 `runtime/` 内相应的许可证文件、本文件以及 `licenses/` 目录。

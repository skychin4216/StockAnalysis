# StockAnalysis 工具清单与安装指南

> 本文档列出本软件运行 / 构建 / 文档处理所需的全部外部工具。
> 把仓库整体拷贝到新机器后，运行根目录的 **`setup_env.ps1`（Windows）** 或 **`setup_env.sh`（Linux/macOS）** 即可自动下载安装（Python 依赖 + pandoc）。
> 若自动安装失败，按下方「手动安装」逐项补齐即可。

---

## 1. 运行时（必需）

| 工具 | 版本 | 用途 | 安装方式 |
|------|------|------|----------|
| **Python** | 3.10+ | 所有 `smalltools/` 守护、回溯、选股引擎 | [python.org](https://www.python.org/downloads/)（安装时勾选 *Add to PATH*）；或 `winget install Python.Python.3.11` |
| **pip 依赖** | — | 见 `requirements.txt` | `pip install -r requirements.txt`（已含在 setup 脚本） |

`requirements.txt` 中的关键第三方包（smalltools 实际 import 的）：
- 数值/数据：`numpy`、`pandas`、`scipy`、`scikit-learn`
- 网络：`requests`
- 图表/报表：`matplotlib`、`plotly`、`openpyxl`、`Pillow`
- 加解密：`cryptography`
- **文档解析**：`pdfplumber`（PDF 文本）、`python-docx`（DOCX）、`pypdf`（PDF）、`PyMuPDF`（PDF/图）、`lxml`、`beautifulsoup4`（HTML）
- 数据源（本机网络常被限，按需）：`akshare`、`tushare`、`yfinance`

> 文档提取（PDF/DOCX）实际只需 `pdfplumber` + `python-docx` + `pypdf` + `PyMuPDF`，已随 requirements 一并安装。**pandoc 是 docx↔markdown 互转的通用兜底工具，非强制**。

---

## 2. 文档转换（可选但推荐）

| 工具 | 用途 | 安装方式 |
|------|------|----------|
| **pandoc** | `.docx` / `.md` / `.html` / `.pdf` 互转，文档批处理 | `winget install Pandoc.Pandoc`；或 `choco install pandoc`；或 [官网](https://pandoc.org/installing.html) 下载安装包 |

常见用法：
```bash
# DOCX → 纯文本
pandoc input.docx -t plain -o output.txt
# DOCX → Markdown
pandoc input.docx -t markdown -o output.md
```

若 pandoc 不可用，Python 侧可用：
```python
import pdfplumber                      # PDF 文本
import docx                           # DOCX 文本（python-docx）
from pypdf import PdfReader           # PDF 文本（备选）
import fitz                           # PyMuPDF：PDF 页面/图片
```

---

## 3. Android APK 构建（仅在本机编译安装包时需要）

| 工具 | 版本 | 用途 | 安装方式 |
|------|------|------|----------|
| **JDK** | 17 | 编译 Android（Gradle 需要） | 随 Android Studio 安装，或单独装 OpenJDK 17 |
| **Android SDK** | 最新稳定 | SDK Platform / Build-Tools | Android Studio → SDK Manager |
| **Gradle** | 仓库内 `gradlew` 已包装 | 构建系统 | **无需单独安装**，用仓库内 `gradlew` / `gradlew.bat` 即可 |
| **Android Studio** | 2023.3+ (Hedgehog) | IDE / SDK 管理 | [developer.android.com/studio](https://developer.android.com/studio) |

编译验证：
```bash
./gradlew :app:compileDebugKotlin      # Linux/macOS
gradlew.bat :app:compileDebugKotlin    # Windows
```
> 注：Android Studio 的 Gradle 源码下载在 Windows 上可能触发 `MAX_PATH` 限制，参见项目 AGENTS.md 的 `LongPathsEnabled` 修复说明。

---

## 4. PC 守护 / 推送（运行期）

- 守护进程在 `E:\Android\StockAnalysis`（运行环境）启动：`python smalltools/_daemon_ctl.py restart all`
- 推送通道：`smalltools/push_channel.py`（企业微信 / PushPlus / **QQ 邮箱 SMTP** 均已实现）
- 数据单一事实源：`data/kline_store.json`（688 只全历史）；ETF 持仓 `data/_etf_holdings.json`
- 选股主线：`app/src/main/assets/usecases/*.xml` + `usecase_pipeline.py`（PC / APK 双端共用）

---

## 5. 一键安装脚本说明

- `setup_env.ps1`：Windows，自动装 Python（winget/choco）、pandoc、pip 依赖，并校验 JDK/Gradle。
- `setup_env.sh`：Linux/macOS，同上（apt/brew/dnf）。
- 两份脚本都**只装运行所需**，不会改动业务代码；Android 编译所需的 JDK/SDK 仅做校验提示，需你通过 Android Studio 安装。

> 复制仓库到离线环境时，可先在有网的机器执行 `pip download -r requirements.txt -d ./wheels` 缓存 wheel 包，再到离线机器 `pip install --no-index --find-links ./wheels -r requirements.txt`。

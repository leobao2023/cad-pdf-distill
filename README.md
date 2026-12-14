# cad-pdf-distill：本地 PDF / CAD 蒸馏工具

把 **PDF、DWG、DXF** 批量解析并提炼成结构化笔记，**自动导入 Obsidian 知识库并清理临时解析产物**。全程在本机运行，不上传任何资料：

- **PDF**：PyMuPDF 拆页 → 本机 Ollama 视觉模型识别图文与表格
- **CAD**：ODA File Converter 把 DWG 转 DXF → ezdxf 提取图层、文字、标注、图块、闭合轮廓坐标与面积，并渲染预览图

---

## 一、下载（先装好这些）

| 工具 | 用途 | 下载链接 |
| :--- | :--- | :--- |
| **本工具** | 蒸馏脚本与启动器 | [Releases 下载最新版 zip](https://github.com/leobao2023/cad-pdf-distill/releases/latest) |
| **Obsidian**（知识库软件） | 管理与查看蒸馏后的结构化笔记、图集和双向链接 | [obsidian.md/download](https://obsidian.md/download) |
| **Ollama**（必装） | 本机运行视觉模型，识别 PDF 页面与 CAD 预览 | [ollama.com/download](https://ollama.com/download) |
| **ODA File Converter**（处理 DWG 必装，只处理 PDF/DXF 可不装） | 把 DWG 转成 DXF，免费 | [opendesign.com 下载页](https://www.opendesign.com/guestfiles/oda_file_converter)，选 Windows x64 的 `.msi` |
| **Python 3.10+** | 运行脚本 | [python.org/downloads](https://www.python.org/downloads/)，安装时勾选 **Add Python to PATH** |

> 建议使用 NVIDIA 显卡，显存 12 GB 以上。Windows 系统。

---

## 二、安装步骤

1. **解压** Releases 里下载的 `cad-pdf-distill-v1.0.0.zip`。
2. **安装依赖**，在解压目录的 PowerShell 里运行：
   ```powershell
   pip install ezdxf matplotlib PyMuPDF Pillow requests filelock
   ```
3. **安装 Obsidian、Ollama 和 ODA File Converter**（链接见上表），按默认选项装完。
4. **拉取视觉模型**（需要联网，约 6 GB，只做一次）：
   ```powershell
   ollama pull qwen3-vl:8b-instruct
   ```
   也可以双击 `00_安装Ollama并拉取模型.bat` 自动检查并拉取。
5. **修改配置**：打开 `scripts\config.json`，把 `obsidian_vault` 改成你自己的 Obsidian 知识库文件夹路径。

> 拉取模型失败、提示 `non-public 198.18.x.x` 时，是代理的 TUN / Fake-IP 模式导致的。关掉 TUN 模式或改用普通系统代理后重试。

---

## 三、使用方法

1. 把要处理的 **PDF、DWG、DXF** 放进 `01_待蒸馏文件` 文件夹。可以整个项目目录一起放，子文件夹会自动递归扫描，原文件不会被改动。
2. 双击 **`一键蒸馏.bat`**。
3. 核对文件数量，输入一个**批次名**（例如 `图集`），按回车开始。运行期间保持窗口打开，电脑不要睡眠。
4. 全部成功入库 Obsidian 且巡检没有新增问题后：
   - **自动清理**：程序会自动删除本次在 `02_解析中间产物` 生成的临时文件（如需保留可在命令行加 `--keep-parsed`）。
   - **自动关机**：窗口显示 **10 秒关机倒计时**，倒计时内按任意键或动鼠标可取消关机。

只想处理几个文件并保持开机，可以把文件或文件夹**拖到 `一键蒸馏.bat` 上**。

### 命令行用法

```powershell
# 批量蒸馏、自动导入 Obsidian 并清理临时解析产物
python -X utf8 scripts\distill.py

# 入库后保留 02_解析中间产物 中的临时文件
python -X utf8 scripts\distill.py --keep-parsed

# 试跑一张图，只保存到本项目，不入库
python -X utf8 scripts\distill.py "01_待蒸馏文件\某图.dwg" --no-sync

# 仅解析 CAD 并生成预览，不调用模型。单位可选 auto、mm、m
python -X utf8 scripts\distill_cad.py --parse-only --unit auto

# 试跑单个 PDF 的前 5 页
python -X utf8 scripts\distill_pdf.py "01_待蒸馏文件\某方案.pdf" --max-pages 5 --no-sync
```

---

## 四、结果在哪里看

- **Obsidian**：打开 `wiki/蒸馏批次/<批次名>.md`，或从 `wiki/index.md` 的「蒸馏批次」进入。CAD 索引在 `wiki/design/CAD图纸蒸馏库/00_CAD图纸蒸馏索引.md`。
- **巡检**：批次结束后会自动运行知识库巡检脚本 `tools\wiki_check.py`。
- **调试缓存**（仅 `--keep-parsed` 或 `--no-sync` 时保留）：`02_解析中间产物\蒸馏批次\<批次名>\`（含 `蒸馏摘要.md`、`layers.csv`、`texts.csv`、`dimensions.csv`、`closed_polylines.csv`、`polyline_vertices.csv`、`report.json`）。

---

## 五、注意事项

- 闭合轮廓面积按模型空间投影计算。用于报规或 BIM 前，请核对图纸单位、重叠和实际边界。
- 外部参照和天正代理对象的内容可能缺失，建议先在天正里导出为 T3 格式再蒸馏。
- 中断后再次运行同一批次名，可复用已完成的页面和 CAD 分段。
- 版权图集、个人项目图纸只在本机处理，不要提交到仓库，`.gitignore` 已默认排除这些目录。

---

## 目录说明

```
01_待蒸馏文件\    放入待处理的 PDF / DWG / DXF
02_解析中间产物\  临时解析产物与缓存（入库后自动清理）
scripts\          核心脚本与配置（config.json 为本机配置）
一键蒸馏.bat      主启动器
00_安装Ollama并拉取模型.bat  检查并安装模型
```

# PDF 和 CAD 本地显卡蒸馏

1. 把 PDF、DWG、DXF 或整套项目目录放进 `01_待蒸馏文件`，双击 `一键蒸馏.bat`。
2. 核对文件数量，输入批次名（例如 `图集`），按回车开始。保留蒸馏窗口，电脑保持唤醒。
3. 全部文件成功入库且巡检没有新增问题后，窗口显示 **10 秒关机倒计时**。倒计时期间在任意窗口按键、移动或点击鼠标，均可取消本次关机。无人操作时，程序请求 Windows 正常关机。

没有可处理文件、运行失败或巡检发现新增问题时，窗口会保留提示。只想临时处理文件并保持开机时，可把文件或文件夹拖到 `一键蒸馏.bat`，也可用下方的命令行方式。

脚本递归扫描子目录，保留原文件和目录结构。DWG 由本机 ODA File Converter 转为 DXF，ezdxf 读取图元，PDF 由 PyMuPDF 拆页。Ollama 在本机显卡上运行 `qwen3-vl:8b-instruct`，从预览和原生文字提炼设计要点。

---

## 目录说明

- `01_待蒸馏文件\` 支持混放 `.pdf`、`.dwg`、`.dxf`，大小写均可。`.ctb` 等配套文件可随原图放置。
- `02_解析中间产物\蒸馏批次\图集\` 是输入 `图集` 后的示例结果目录，按文件保存 `distill_result.json`、预览和缓存。CAD 目录以 `CAD_` 开头。再次输入同一个批次名可复用该批次缓存。
- `03_已归档PDF\` 供手动归档 PDF 使用。
- `scripts\config.json` 管理收件目录、输出路径、模型、CAD 单位和本机知识库路径。

---

## 查看结果

在 Obsidian 中打开 `wiki/蒸馏批次/图集.md`，或从 `wiki/index.md` 的「蒸馏批次」进入。每成功入库一份资料，批次页都会加入对应的来源卡。重跑同一批时，已有的链接会保留。

CAD 目录里的 `蒸馏摘要.md` 可直接阅读。`report.json` 保存原始解析数据，`texts.csv` 和 `dimensions.csv` 中的 `space`、`handle` 可定位模型或布局中的文字、图框属性和尺寸标注。`layers.csv`、`closed_polylines.csv`、`polyline_vertices.csv` 分别记录图层、模型空间闭合多段线和轮廓坐标。

每个 CAD 文件默认渲染一张模型空间总览，模型空间为空时选用图元最多的布局。各布局的原生文字和标注都参与提炼。预览失败时工具改用原生数据。外部参照和天正代理对象的内容可能缺失。闭合轮廓取模型空间的投影面积，复核单位、重叠和实际边界后再使用。

默认同步到本机 Obsidian 知识库 `F:\刘宝的知识库`，批次结束后运行 `tools\wiki_check.py`。CAD 索引在 `wiki\design\CAD图纸蒸馏库\00_CAD图纸蒸馏索引.md`。PDF 沿用规划与建筑方案、室内设计方案的来源卡和案例索引。跨项目做法可结合原图复核后再纳入设计规范库。

## 本机环境

本机已配置 Python、ODA、Ollama 和模型。日常双击 `一键蒸馏.bat` 会自动检查并启动本机服务。启动时显示模型占用的显存，运行中也可在 PowerShell 输入 `ollama ps` 查看 `PROCESSOR`。显卡未启用时工具给出提示并停止推理。中断后再次启动可复用已完成的 CAD 分段和 PDF 页面。

重装时，Python 依赖为 `ezdxf`、`matplotlib`、`PyMuPDF`、`Pillow`、`requests`、`filelock`。DWG 转换器安装包在 `tools\ODAFileConverter_x64.msi`。`00_安装Ollama并拉取模型.bat` 用于检查安装，缺少 Ollama 或模型时需要联网下载。蒸馏时只连接本机 `127.0.0.1:11434`。

---

## 常用命令行速查

```powershell
# 在项目根目录运行，批量蒸馏并同步至 Obsidian
python -X utf8 scripts\distill.py

# 试跑一张图，使用显卡，结果仅保存到本项目
python -X utf8 scripts\distill.py "01_待蒸馏文件\某图.dwg" --no-sync

# 仅解析 CAD 和生成预览，跳过模型与入库。单位可选 auto、mm 或 m
python -X utf8 scripts\distill_cad.py --parse-only --unit auto

# 试跑单个 PDF 的前 5 页
python -X utf8 scripts\distill_pdf.py "01_待蒸馏文件\某方案.pdf" --max-pages 5 --no-sync

# 修改 PDF 的 distill_result.json 后重新同步回 Obsidian 并巡检
python -X utf8 "F:\AI Projects\资料蒸馏\scripts\sync_to_obsidian.py" "F:\AI Projects\资料蒸馏\02_解析中间产物\某方案"
```

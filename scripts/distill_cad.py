# -*- coding: utf-8 -*-
"""本机 ODA 转换、ezdxf 解析、Ollama GPU 图文蒸馏与 Obsidian 入库。"""
from __future__ import annotations

import csv
import glob
import json
import math
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from cad_analysis import analyze_cad, summary_markdown
from sync_to_obsidian import add_to_batch, sha256_file, update_wiki_index

DEFAULT_CAD_CFG = {
    "oda_exe": "auto",
    "oda_output_version": "ACAD2018",
    "unit": "auto",
    "min_polyline_area_m2": 1.0,
    "max_polylines_in_article": 300,
    "max_texts_in_article": 3000,
    "preview_dpi": 200,
    "articles_subdir": "raw/articles/CAD图纸",
    "assets_subdir": "raw/assets/CAD图纸",
    "hub_page": "wiki/design/CAD图纸蒸馏库/00_CAD图纸蒸馏索引.md",
    "source_prefix": "CAD_",
}

INSUNITS = {0: "未指定", 1: "英寸", 2: "英尺", 4: "毫米", 5: "厘米", 6: "米", 14: "分米"}
UNIT_TO_M = {4: 0.001, 5: 0.01, 6: 1.0, 14: 0.1, 1: 0.0254, 2: 0.3048}


# ----------------------------------------------------------------------------- 基础工具
def log(msg: str) -> None:
    print(msg, flush=True)


def md_cell(s: Any) -> str:
    return ' '.join(str(s).split()).replace('|', '｜').replace('[', '［').replace(']', '］')


# ----------------------------------------------------------------------------- DWG → DXF
def find_oda(cad_cfg: dict[str, Any]) -> Path | None:
    if cad_cfg.get("oda_exe") and cad_cfg["oda_exe"] != "auto":
        p = Path(cad_cfg["oda_exe"])
        return p if p.is_file() else None
    hits: list[str] = []
    for base in (r"C:\Program Files\ODA", r"C:\Program Files (x86)\ODA"):
        hits += glob.glob(base + r"\ODAFileConverter*\ODAFileConverter.exe")
    return Path(sorted(hits)[-1]) if hits else None


def dwg_to_dxf(dwg: Path, out_dir: Path, cad_cfg: dict[str, Any]) -> Path:
    oda = find_oda(cad_cfg)
    if not oda:
        raise RuntimeError("请安装 tools 下的 ODAFileConverter_x64.msi，或在 config.json 设置 cad.oda_exe")
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tin, tempfile.TemporaryDirectory() as tout:
        src = Path(tin) / ("input" + dwg.suffix.lower())
        shutil.copy2(dwg, src)
        cmd = [str(oda), tin, tout, cad_cfg["oda_output_version"], "DXF", "0", "1", "*.DWG"]
        log("  [ODA] DWG → DXF 转换中 ...")
        startup = None
        if hasattr(subprocess, 'STARTUPINFO'):
            startup = subprocess.STARTUPINFO()
            startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
        result = subprocess.run(cmd, timeout=900, capture_output=True, startupinfo=startup)
        produced = list(Path(tout).glob("*.dxf"))
        if result.returncode or not produced:
            errs = list(Path(tout).glob("*.err"))
            detail = errs[0].read_text(errors="ignore")[:500] if errs else result.stderr.decode(errors='replace')[:500]
            raise RuntimeError(f"ODA 转换失败，退出码 {result.returncode}。{detail}")
        target = out_dir / 'converted.dxf'
        shutil.copyfile(produced[0], target)
    return target


# ----------------------------------------------------------------------------- 解析
def poly_points(entity, flatten: float) -> list[tuple[float, float]] | None:
    from ezdxf import path as ezpath

    try:
        p = ezpath.make_path(entity)
        pts = [(v.x, v.y) for v in p.flattening(flatten)]
    except Exception:
        return None
    if len(pts) >= 2 and math.dist(pts[0], pts[-1]) < 1e-9:
        pts = pts[:-1]
    return pts if len(pts) >= 3 else None


def is_closed(e) -> bool:
    t = e.dxftype()
    if t == "LWPOLYLINE":
        if e.closed:
            return True
        pts = list(e.vertices())
        return len(pts) > 2 and math.dist(pts[0], pts[-1]) < 1e-6
    if t == "POLYLINE":
        if e.is_2d_polyline or e.is_3d_polyline:
            if e.is_closed:
                return True
            pts = [v.dxf.location for v in e.vertices]
            return len(pts) > 2 and (pts[0] - pts[-1]).magnitude < 1e-6
    return False


def shoelace(pts: list[tuple[float, float]]) -> tuple[float, float, tuple[float, float]]:
    a = 0.0
    cx = cy = 0.0
    per = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        c = x1 * y2 - x2 * y1
        a += c
        cx += (x1 + x2) * c
        cy += (y1 + y2) * c
        per += math.hypot(x2 - x1, y2 - y1)
    a *= 0.5
    if abs(a) > 1e-12:
        cx /= 6 * a
        cy /= 6 * a
    else:
        cx = sum(p[0] for p in pts) / n
        cy = sum(p[1] for p in pts) / n
    return abs(a), per, (cx, cy)


def entity_text(e) -> str:
    t = e.dxftype()
    try:
        if t == "MTEXT":
            return e.plain_text().strip()
        if t in ("TEXT", "ATTRIB", "ATTDEF"):
            return e.plain_text().strip()
    except Exception:
        return (e.dxf.get("text", "") or "").strip()
    return ""


def dimension_text(entity) -> str:
    # 布局标注经常带比例和覆盖值，优先采用图上显示的文字。
    block = entity.get_geometry_block()
    if block is not None:
        label = ' '.join(entity_text(item) for item in block if item.dxftype() in ('TEXT', 'MTEXT')).strip()
        if label:
            return label
    label = entity.dxf.get('text', '').strip()
    return label if '<>' not in label else ''


def parse_dxf(dxf_path: Path, cad_cfg: dict[str, Any], unit_arg: str) -> dict[str, Any]:
    import ezdxf
    from ezdxf import recover

    try:
        doc = ezdxf.readfile(str(dxf_path))
        audit_errors = None
    except (ezdxf.DXFError, UnicodeError, ValueError):
        doc, auditor = recover.readfile(str(dxf_path))
        audit_errors = len(auditor.errors)
    hdr = doc.header

    insunits = int(hdr.get("$INSUNITS", 0) or 0)
    extmin = tuple(hdr.get("$EXTMIN", (0, 0, 0)))[:2]
    extmax = tuple(hdr.get("$EXTMAX", (0, 0, 0)))[:2]

    # 图元统计
    type_cnt: Counter = Counter()
    layer_cnt: Counter = Counter()
    insert_cnt: Counter = Counter()
    proxies: Counter = Counter()
    texts: list[dict[str, Any]] = []
    dimensions = []
    polys_raw = []
    for space in doc.layouts:
        for e in space:
            t = e.dxftype()
            type_cnt[t] += 1
            layer = e.dxf.get('layer', '0')
            layer_cnt[layer] += 1
            if t in ('TEXT', 'MTEXT', 'INSERT'):
                if t == 'INSERT':
                    insert_cnt[e.dxf.name] += 1
                for item in e.attribs if t == 'INSERT' else (e,):
                    s = entity_text(item)
                    if not s:
                        continue
                    ip = item.dxf.get('insert', (0, 0, 0))
                    texts.append({
                        'space': space.name, 'handle': e.dxf.handle, 'layer': item.dxf.get('layer', layer),
                        'type': item.dxftype(), 'tag': item.dxf.tag if t == 'INSERT' else '',
                        'block': e.dxf.name if t == 'INSERT' else '', 'x': ip[0], 'y': ip[1],
                        'height': item.dxf.get('char_height' if t == 'MTEXT' else 'height', 0), 'text': s,
                    })
            elif t == 'DIMENSION':
                dimensions.append({'space': space.name, 'handle': e.dxf.handle, 'layer': layer,
                                   'style': e.dxf.dimstyle, 'display': dimension_text(e)})
            elif space.is_modelspace and t in ('LWPOLYLINE', 'POLYLINE') and is_closed(e):
                polys_raw.append(e)
            elif t == 'ACAD_PROXY_ENTITY':
                proxies['代理对象'] += 1

    # 单位判定
    if unit_arg in ("mm", "m"):
        unit_name, to_m, unit_note = ("毫米", 0.001, "命令行指定") if unit_arg == "mm" else ("米", 1.0, "命令行指定")
    elif insunits in UNIT_TO_M:
        unit_name, to_m, unit_note = INSUNITS[insunits], UNIT_TO_M[insunits], "图纸 $INSUNITS"
    elif extmin[0] > extmax[0] or extmin[1] > extmax[1]:
        unit_name, to_m, unit_note = '毫米', 0.001, '图形范围和单位缺失，暂按毫米处理，请复核'
    else:
        w = abs(extmax[0] - extmin[0])
        hgt = abs(extmax[1] - extmin[1])
        span = max(w, hgt)
        if span > 20000:
            unit_name, to_m, unit_note = "毫米", 0.001, f"$INSUNITS 未指定，按图形范围 {span:,.0f} 推断为毫米（请人工复核）"
        else:
            unit_name, to_m, unit_note = "米", 1.0, f"$INSUNITS 未指定，按图形范围 {span:,.0f} 推断为米（请人工复核）"

    # 闭合轮廓
    flatten = 0.0001 / to_m  # 约 0.1 mm 弦高误差
    polylines = []
    min_area = float(cad_cfg["min_polyline_area_m2"])
    for e in polys_raw:
        pts = poly_points(e, max(flatten, 1e-6))
        if not pts:
            continue
        area_u, per_u, (cx, cy) = shoelace(pts)
        area_m2 = area_u * to_m * to_m
        if area_m2 < min_area:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        polylines.append({
            "handle": e.dxf.handle, "layer": e.dxf.get("layer", "0"), "vertices": len(pts),
            "area_m2": round(area_m2, 2), "perimeter_m": round(per_u * to_m, 2),
            "centroid_x": round(cx, 4), "centroid_y": round(cy, 4),
            "bbox_w_m": round((max(xs) - min(xs)) * to_m, 2), "bbox_h_m": round((max(ys) - min(ys)) * to_m, 2),
            "points": [[round(x, 4), round(y, 4)] for x, y in pts],
        })
    polylines.sort(key=lambda d: d["area_m2"], reverse=True)

    # 图层表
    layers = []
    for lay in doc.layers:
        n = lay.dxf.name
        layers.append({
            "name": n, "color": lay.dxf.get("color", 7), "true_color": lay.dxf.get("true_color", None),
            "linetype": lay.dxf.get("linetype", "Continuous"), "lineweight": lay.dxf.get("lineweight", -3),
            "on": lay.is_on(), "frozen": lay.is_frozen(), "locked": lay.is_locked(),
            "plot": bool(lay.dxf.get("plot", 1)), "entities": layer_cnt.get(n, 0),
        })
    layers.sort(key=lambda d: (-d["entities"], d["name"]))

    # 样式
    text_styles = [{"name": s.dxf.name, "font": s.dxf.get("font", ""), "bigfont": s.dxf.get("bigfont", ""),
                    "height": s.dxf.get("height", 0), "width": s.dxf.get("width", 1)} for s in doc.styles]
    dim_styles = []
    for d in doc.dimstyles:
        dim_styles.append({"name": d.dxf.name, "dimscale": d.dxf.get("dimscale", 1), "dimtxt": d.dxf.get("dimtxt", 0),
                           "dimasz": d.dxf.get("dimasz", 0), "dimtxsty": d.dxf.get("dimtxsty", ""),
                           "dimlfac": d.dxf.get("dimlfac", 1)})
    linetypes = [lt.dxf.name for lt in doc.linetypes]

    # 图块（含块内文字，每个块只取一次）
    blocks = []
    for blk in doc.blocks:
        n = blk.name
        if blk.is_any_layout or (n.startswith('*') and not insert_cnt[n]):
            continue
        inner = []
        for be in blk:
            if be.dxftype() in ("TEXT", "MTEXT"):
                s = entity_text(be)
                if s:
                    inner.append(s)
        blocks.append({"name": n, "inserts": insert_cnt.get(n, 0), "entities": len(blk), "texts": inner})
    blocks.sort(key=lambda d: (-d["inserts"], d["name"]))

    layouts = [{"name": lo.name, "entities": len(lo)} for lo in doc.layouts if not lo.is_modelspace]

    classes = sorted({c.dxf.name for c in doc.classes} if hasattr(doc, "classes") else [])
    tangent_classes = [c for c in classes if c.upper().startswith(("TDB", "TCH", "TANGENT", "TARCH"))]

    return {
        "file": dxf_path.name,
        "acadver": hdr.get("$ACADVER", ""),
        "codepage": hdr.get("$DWGCODEPAGE", ""),
        "insunits": insunits, "unit_name": unit_name, "unit_to_m": to_m, "unit_note": unit_note,
        "extmin": extmin, "extmax": extmax, "audit_errors": audit_errors,
        "entity_types": dict(type_cnt.most_common()), "proxies": dict(proxies), "tangent_classes": tangent_classes,
        "layers": layers, "text_styles": text_styles, "dim_styles": dim_styles, "linetypes": linetypes,
        "blocks": blocks, "layouts": layouts, "texts": texts, "polylines": polylines,
        "dimensions": dimensions, "xrefs": [b.name for b in doc.blocks if b.block.is_xref],
        "_doc": doc,
    }


# ----------------------------------------------------------------------------- 输出
def render_preview(doc, out_png: Path, dpi: int) -> str | None:
    fig = None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
        from ezdxf.addons.drawing.config import (
            Configuration, BackgroundPolicy, ColorPolicy, HatchPolicy, ImagePolicy, LinePolicy,
        )
        from ezdxf.fonts import fonts

        space = doc.modelspace()
        if not any(e.dxftype() != 'VIEWPORT' for e in space):
            space = max(doc.layouts, key=len)
        if not len(space):
            return None
        fig = plt.figure(figsize=(16, 11))
        ax = fig.add_axes([0, 0, 1, 1])
        ctx = RenderContext(doc)
        if Path('C:/Windows/Fonts/simhei.ttf').is_file():
            ctx.fonts = dict.fromkeys(ctx.fonts, fonts.get_font_face('simhei.ttf'))
        cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK,
                            hatch_policy=HatchPolicy.SHOW_OUTLINE, line_policy=LinePolicy.SOLID,
                            image_policy=ImagePolicy.IGNORE)
        Frontend(ctx, MatplotlibBackend(ax, adjust_figure=False), config=cfg).draw_layout(space, finalize=True)
        if not ax.has_data():
            return None
        out_png.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out_png, dpi=dpi, facecolor="white")
        return space.name
    except Exception as ex:
        log(f"  [预览] 渲染失败，改用 CAD 原生数据。{ex}")
        return None
    finally:
        if fig is not None:
            plt.close(fig)


def write_parsed(rep: dict[str, Any], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in rep.items() if not k.startswith("_")}
    with open(out / "layers.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rep["layers"][0].keys()) if rep["layers"] else ["name"])
        w.writeheader()
        w.writerows(rep["layers"])
    with open(out / "texts.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["space", "handle", "layer", "type", "tag", "block", "x", "y", "height", "text"])
        w.writeheader()
        w.writerows(rep["texts"])
    with open(out / 'dimensions.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['space', 'handle', 'layer', 'style', 'display'])
        w.writeheader()
        w.writerows(rep['dimensions'])
    with open(out / "closed_polylines.csv", "w", newline="", encoding="utf-8-sig") as f:
        cols = ["handle", "layer", "vertices", "area_m2", "perimeter_m", "centroid_x", "centroid_y", "bbox_w_m", "bbox_h_m"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for p in rep["polylines"]:
            w.writerow({k: p[k] for k in cols})
    with open(out / "polyline_vertices.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["handle", "layer", "area_m2", "点号", "X", "Y"])
        for p in rep["polylines"]:
            for i, (x, y) in enumerate(p["points"], 1):
                w.writerow([p["handle"], p["layer"], p["area_m2"], f"J{i}", x, y])
    (out / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def build_article(rep: dict[str, Any], stem: str, src_path: Path, preview_rel: str | None,
                  parsed_dir: Path, cad_cfg: dict[str, Any]) -> str:
    L = ['---', f'title: "{stem}（CAD 解析原文）"', f'cad_sha256: "{rep["source_sha256"]}"',
         'tags: [CAD图纸, 原始解析稿]', '---', '']
    L.append(f"# {src_path.stem}（CAD 解析原文）\n")
    L.append(f"- **原始文件**：`{src_path}`")
    L.append(f"- **DXF 版本** `{rep['acadver']}`　**代码页** `{rep['codepage']}`")
    if rep['audit_errors'] is not None:
        L.append(f"- 尝试修复读取，剩余错误 {rep['audit_errors']} 项")
    L.append(f"- **图形单位**：{rep['unit_name']}（{rep['unit_note']}）")
    if all(low <= high for low, high in zip(rep['extmin'], rep['extmax'])):
        L.append(f"- **图形范围** X {rep['extmin'][0]:,.3f} ~ {rep['extmax'][0]:,.3f}，Y {rep['extmin'][1]:,.3f} ~ {rep['extmax'][1]:,.3f}")
    L.append(f"- **完整数据** `{parsed_dir}`（`layers.csv`、`texts.csv`、`dimensions.csv`、`closed_polylines.csv`、`polyline_vertices.csv`、`report.json`）\n")
    if rep['xrefs']:
        L.append(f"> [!warning] 图纸包含 {len(rep['xrefs'])} 个外部参照，解析范围为当前文件。\n")
    if preview_rel:
        L.append(f"### {md_cell(rep['preview_space'])} 预览\n\n![[{preview_rel}]]\n")

    L.append("## 一、图元统计\n")
    L.append("| 图元类型 | 数量 |\n| :--- | ---: |")
    for k, v in rep["entity_types"].items():
        L.append(f"| {k} | {v} |")
    if rep["proxies"]:
        L.append("\n> [!WARNING] 检测到代理对象（多为未导出的天正自定义对象），其几何/文字可能未被解析。建议先在天正中执行「图纸导出」为 T3 格式再蒸馏。\n")
        for k, v in rep["proxies"].items():
            L.append(f"- `{k}`：{v}")
    if rep["tangent_classes"]:
        L.append(f"\n- 天正相关类：{', '.join('`'+c+'`' for c in rep['tangent_classes'])}")

    L.append("\n## 二、图层表\n")
    L.append("| 图层 | 颜色 | 线型 | 线宽 | 状态 | 打印 | 图元数 |\n| :--- | ---: | :--- | ---: | :--- | :--- | ---: |")
    for l in rep["layers"]:
        st = "关" if not l["on"] else ("冻结" if l["frozen"] else "开")
        if l["locked"]:
            st += "/锁"
        lw = l["lineweight"]
        lw_s = {-1: "ByLayer", -2: "ByBlock", -3: "默认"}.get(lw, f"{lw/100:.2f}mm" if isinstance(lw, int) else lw)
        L.append(f"| {md_cell(l['name'])} | {l['color']} | {md_cell(l['linetype'])} | {lw_s} | {st} | {'是' if l['plot'] else '否'} | {l['entities']} |")

    L.append("\n## 三、文字样式与标注样式\n")
    L.append("| 文字样式 | 字体 | 大字体 | 固定字高 | 宽度因子 |\n| :--- | :--- | :--- | ---: | ---: |")
    for s in rep["text_styles"]:
        L.append(f"| {md_cell(s['name'])} | {md_cell(s['font'])} | {md_cell(s['bigfont'])} | {s['height']} | {s['width']} |")
    L.append("\n| 标注样式 | 全局比例 DIMSCALE | 文字高 DIMTXT | 箭头 DIMASZ | 文字样式 | 线性比例 DIMLFAC |\n| :--- | ---: | ---: | ---: | :--- | ---: |")
    for d in rep["dim_styles"]:
        L.append(f"| {md_cell(d['name'])} | {d['dimscale']} | {d['dimtxt']} | {d['dimasz']} | {md_cell(d['dimtxsty'])} | {d['dimlfac']} |")
    L.append(f"\n- **线型**：{', '.join('`'+md_cell(x)+'`' for x in rep['linetypes'])}")
    if rep["layouts"]:
        L.append("- **布局**：" + "、".join(f"`{md_cell(lo['name'])}`（{lo['entities']} 图元）" for lo in rep["layouts"]))

    L.append("\n## 四、图块清单（按插入次数）\n")
    L.append("| 图块名 | 插入次数 | 块内图元 | 块内文字/属性 |\n| :--- | ---: | ---: | :--- |")
    for b in rep["blocks"][:300]:
        L.append(f"| {md_cell(b['name'])} | {b['inserts']} | {b['entities']} | {md_cell('；'.join(b['texts'])[:200])} |")
    if len(rep["blocks"]) > 300:
        L.append(f"\n> 共 {len(rep['blocks'])} 个图块，此处列前 300 个。")

    pl = rep["polylines"]
    L.append(f"\n## 五、模型空间闭合轮廓（面积 ≥ {cad_cfg['min_polyline_area_m2']}㎡，共 {len(pl)} 个，按面积降序）\n")
    if pl:
        by_layer: dict[str, list[float]] = defaultdict(list)
        for p in pl:
            by_layer[p["layer"]].append(p["area_m2"])
        L.append("### 按图层汇总\n")
        L.append("| 图层 | 轮廓数 | 面积合计（㎡） |\n| :--- | ---: | ---: |")
        for lay, arr in sorted(by_layer.items(), key=lambda kv: -sum(kv[1])):
            L.append(f"| {md_cell(lay)} | {len(arr)} | {sum(arr):,.2f} |")
        L.append("\n### 轮廓明细\n")
        L.append("| # | 图层 | 面积（㎡） | 周长（m） | 外包尺寸（m） | 形心 X | 形心 Y | 顶点数 | 句柄 |\n| ---: | :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- |")
        for i, p in enumerate(pl[: int(cad_cfg["max_polylines_in_article"])], 1):
            L.append(f"| {i} | {md_cell(p['layer'])} | {p['area_m2']:,.2f} | {p['perimeter_m']:,.2f} | {p['bbox_w_m']}×{p['bbox_h_m']} | {p['centroid_x']:.3f} | {p['centroid_y']:.3f} | {p['vertices']} | `{p['handle']}` |")
        L.append("\n### 最大 5 个轮廓的顶点坐标（含曲线离散点）\n")
        for i, p in enumerate(pl[:5], 1):
            L.append(f"**#{i}　图层 `{md_cell(p['layer'])}`　面积 {p['area_m2']:,.2f}㎡**\n")
            L.append("| 点号 | X | Y |\n| :--- | ---: | ---: |")
            for j, (x, y) in enumerate(p["points"][:200], 1):
                L.append(f"| J{j} | {x:.4f} | {y:.4f} |")
            L.append("")
    else:
        L.append("符合筛选条件的闭合轮廓为 0 个。")

    tx = rep["texts"]
    L.append(f"\n## 六、文字和属性（共 {len(tx)} 条，按空间和图层分组）\n")
    groups = defaultdict(list)
    for t in tx:
        groups[t['space'], t['layer']].append(t)
    shown = 0
    cap = int(cad_cfg["max_texts_in_article"])
    for (space, lay), arr in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if shown >= cap:
            break
        arr.sort(key=lambda t: (-round(t["y"], 0), t["x"]))
        L.append(f"### {md_cell(space)} · 图层 `{md_cell(lay)}`（{len(arr)} 条）\n")
        for t in arr:
            if shown >= cap:
                break
            prefix = f"[{t['block']}·{t['tag']}] " if t["type"] == "ATTRIB" else ""
            L.append(f"- `{t['handle']}` {md_cell(prefix + t['text'])}")
            shown += 1
        L.append("")
    if len(tx) > cap:
        L.append(f"> 文字过多，文章仅收录前 {cap} 条，完整内容见 `texts.csv`。")
    L.append(f"\n## 七、尺寸标注（共 {len(rep['dimensions'])} 条，完整记录见 `dimensions.csv`）\n")
    for dim in rep['dimensions'][:100]:
        if dim['display']:
            L.append(f"- `{dim['handle']}` {md_cell(dim['space'])} · {md_cell(dim['layer'])} · {md_cell(dim['display'])}")
    return "\n".join(L) + "\n"


def build_card(rep: dict, stem: str, src_path: Path, article_rel: str, sha: str, cad_cfg: dict, result: dict) -> str:
    today = date.today().isoformat()
    pl = rep["polylines"]
    top = "；".join(f"`{p['layer']}` {p['area_m2']:,.2f}㎡" for p in pl[:3]) or "无"
    top_layers = "、".join(f"`{l['name']}`" for l in rep["layers"][:8] if l["entities"])
    return f"""---
title: "{stem}（CAD图纸）"
source_path: "{article_rel}.md"
source_sha256: "{sha}"
compiled: {today}
category: "CAD图纸"
sub_category: "CAD图纸解析"
original_cad_path: "{str(src_path).replace(chr(92), '/')}"
tags: [来源, CAD图纸, 本地蒸馏]
---

# {src_path.stem}（CAD 图纸）

本机模型 `{result['vision_model']}` 根据图纸资料提炼。图纸含 {sum(rep['entity_types'].values())} 个图元、{len(rep['layers'])} 个图层、{len(rep['texts'])} 条文字、{len(rep['dimensions'])} 条标注。

## 用途

查阅设计做法、图层和标注，按图号或图元句柄核对原文。[[{article_rel}|打开完整解析原文]]

## 图纸蒸馏

{summary_markdown(result['project_summary'])}

## 图纸数据

- **图形单位** {rep['unit_name']}（{rep['unit_note']}）
- **主要图层** {top_layers or '无'}
- **最大闭合轮廓** {top}
- **需核对的参照与代理** 外部参照 {len(rep['xrefs'])} 个，代理对象 {sum(rep['proxies'].values())} 个

## 适用条件

- 模型按当前文件提炼，尺寸、做法和外部参照请结合原图核对。模型空间轮廓按投影面积计算，可能重叠。
- 完整数据见解析原文顶部列出的中间产物目录。

## 原文

[[{article_rel}|打开《{stem}》CAD 解析原文]]

## 相关页面

[[{cad_cfg['hub_page'][:-3]}|CAD 图纸蒸馏索引]] · [[wiki/index|分类索引]]
"""


HUB_HEADER = """---
title: CAD图纸蒸馏索引
tags: [CAD图纸, 索引, 本地蒸馏]
---

# 00｜CAD 图纸蒸馏索引

通过 `一键蒸馏.bat` 收录的 DWG 和 DXF 图纸。来源卡包含设计摘要、图层、标注和原文入口。

[[wiki/index|Wiki 总索引]]

| 图纸来源卡 | 单位 | 图层 | 文字 | 闭合轮廓 | 入库日期 |
| :--- | :--- | ---: | ---: | ---: | :--- |
"""


def upsert_table_row(lines: list[str], header_idx: int, key: str, row: str) -> list[str]:
    """在 header_idx 之后的第一张 markdown 表格内 upsert 一行（key 命中则替换，否则追加到表尾）。"""
    i = header_idx + 1
    while i < len(lines) and not lines[i].lstrip().startswith("|"):
        i += 1
    start = i
    while i < len(lines) and lines[i].lstrip().startswith("|"):
        i += 1
    end = i
    for j in range(start, end):
        if key in lines[j]:
            lines[j] = row
            return lines
    lines.insert(end, row)
    return lines


def sync_obsidian(rep, stem, src_path, parsed_dir, cfg, preview_png: Path | None, result: dict) -> str:
    cad_cfg = cfg["cad"]
    batch = result.get('batch_name')
    if batch:
        stem = f'{batch}｜{stem}'
    vault = Path(cfg["obsidian_vault"])
    art_dir = vault / cad_cfg["articles_subdir"]
    art_dir.mkdir(parents=True, exist_ok=True)
    preview_rel = None
    if preview_png and preview_png.exists():
        asset_dir = vault / cad_cfg["assets_subdir"] / stem
        asset_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(preview_png, asset_dir / "预览.png")
        preview_rel = f"{cad_cfg['assets_subdir']}/{stem}/预览.png"

    article_rel = f"{cad_cfg['articles_subdir']}/{stem}_CAD解析原文"
    art_path = vault / (article_rel + ".md")
    article = build_article(rep, stem, src_path, preview_rel, parsed_dir, cad_cfg)
    if not art_path.is_file() or art_path.read_text('utf-8') != article:
        art_path.write_text(article, encoding='utf-8')
    sha = sha256_file(art_path)

    sources = vault / cfg.get('obsidian_sources_subdir', 'wiki/sources')
    sources.mkdir(parents=True, exist_ok=True)
    card_path = sources / f"{cad_cfg['source_prefix']}{stem}.md"
    source_field = f'source_path: "{article_rel}.md"'
    if not card_path.is_file():
        for other in sources.glob('*.md'):
            with other.open(encoding='utf-8-sig') as file:
                if source_field in file.read(2048).splitlines():
                    card_path = other
                    break
    existing = card_path.read_text('utf-8-sig') if card_path.is_file() else ''
    if existing and source_field not in existing.splitlines():
        raise ValueError(f'来源卡对应另一份资料，请核对 {card_path}')
    if f'source_sha256: "{sha}"' not in existing:
        card_path.write_text(build_card(rep, stem, src_path, article_rel, sha, cad_cfg, result), encoding='utf-8')
    card_key = card_path.relative_to(vault).with_suffix('').as_posix()
    card_link = f'[[{card_key}]]'

    # 索引页（hub）
    hub = vault / cad_cfg["hub_page"]
    hub.parent.mkdir(parents=True, exist_ok=True)
    if not hub.exists():
        hub.write_text(HUB_HEADER, encoding="utf-8")
    hl = hub.read_text(encoding="utf-8").splitlines()
    hidx = next((k for k, s in enumerate(hl) if s.startswith("| 图纸来源卡")), None)
    row = f"| {card_link} | {rep['unit_name']} | {len(rep['layers'])} | {len(rep['texts'])} | {len(rep['polylines'])} | {date.today().isoformat()} |"
    if hidx is None:
        hl += ["", "| 图纸来源卡 | 单位 | 图层 | 文字 | 闭合轮廓 | 入库日期 |", "| :--- | :--- | ---: | ---: | ---: | :--- |", row]
    else:
        hl = upsert_table_row(hl, hidx - 1, card_link, row)
    hub.write_text("\n".join(hl) + "\n", encoding="utf-8")

    # wiki/index.md
    idx = vault / "wiki" / "index.md"
    text = idx.read_text(encoding='utf-8') if idx.is_file() else '# 分类索引\n'
    il = text.splitlines()
    hub_link = f"[[{cad_cfg['hub_page'][:-3]}|CAD 图纸蒸馏索引]]"
    if hub_link not in text:
        sec = next((k for k, s in enumerate(il) if s.strip() == "## 建筑设计与项目"), None)
        if sec is not None:
            k = sec + 1
            while k < len(il) and not il[k].startswith("## "):
                k += 1
            while k > sec + 1 and not il[k - 1].strip():
                k -= 1
            il.insert(k, f'- {hub_link}')
        else:
            il += ['', '## 建筑设计与项目', '', f'- {hub_link}']
    updated = '\n'.join(il) + '\n'
    if text != updated:
        idx.write_text(updated, encoding='utf-8')
    update_wiki_index(vault, card_path.stem, 'CAD图纸', md_cell(result['project_summary']['summary']),
                      section='CAD 图纸', sources=sources.relative_to(vault).as_posix())

    # log.md
    logp = vault / "wiki" / "log.md"
    entry = (f"\n\n## {date.today().isoformat()} · 本地蒸馏 CAD 图纸：{stem}\n\n"
             f"- 归档解析原文 [[{article_rel}|{stem}_CAD解析原文]]，建立 {card_link}（SHA-256: `{sha[:12]}…`），"
             f"同步更新 [[{cad_cfg['hub_page'][:-3]}|CAD 图纸蒸馏索引]] 与 [[wiki/index|分类索引]]。\n")
    if not logp.is_file() or f'{card_link}（SHA-256: `{sha[:12]}' not in logp.read_text('utf-8'):
        with open(logp, 'a', encoding='utf-8') as f:
            f.write(entry)
    if batch:
        add_to_batch(vault, batch, card_path)
    return str(card_path)


# ----------------------------------------------------------------------------- 主流程
def process(src: Path, cfg: dict[str, Any], args, *, model: str | None, name: str) -> None:
    cad_cfg = cfg["cad"]
    parsed_dir = Path(cfg["parsed_dir"]) / f"CAD_{name}"
    parsed_dir.mkdir(parents=True, exist_ok=True)
    source_sha = sha256_file(src)
    key = [source_sha, args.unit, args.no_preview, cad_cfg['oda_output_version'],
           cad_cfg['preview_dpi'], cad_cfg['min_polyline_area_m2']]
    report = parsed_dir / 'report.json'
    preview = parsed_dir / '预览.png'
    rep = {}
    if report.is_file():
        try:
            rep = json.loads(report.read_text('utf-8'))
        except ValueError:
            pass
    if rep.get('parse_key') == key and (args.no_preview or (rep.get('preview_space') and preview.is_file())):
        log('  [缓存] 已有相同图纸的解析数据')
    else:
        dxf = dwg_to_dxf(src, parsed_dir, cad_cfg) if src.suffix.lower() == '.dwg' else src
        log('  [解析] 正在读取模型和布局 ...')
        rep = parse_dxf(dxf, cad_cfg, args.unit)
        rep.update(file=src.name, parse_key=key, source_sha256=source_sha, preview_space=None)
        doc = rep.pop('_doc')
        if not args.no_preview:
            log('  [预览] 正在渲染图纸 ...')
            rep['preview_space'] = render_preview(doc, preview, int(cad_cfg['preview_dpi']))
        del doc
        write_parsed(rep, parsed_dir)
    if not rep['preview_space']:
        preview = None
        log('  [预览] 本次使用原生 CAD 数据')
    log(f"  [解析] 图层 {len(rep['layers'])}｜文字 {len(rep['texts'])}｜尺寸标注 {len(rep['dimensions'])}｜闭合轮廓 {len(rep['polylines'])}｜单位 {rep['unit_name']}")
    log(f"  [输出] 中间产物：{parsed_dir}")
    if args.parse_only:
        return
    result = analyze_cad(src, rep, preview, parsed_dir, cfg, model)
    log(f"  [蒸馏] {parsed_dir / '蒸馏摘要.md'}")
    if not args.no_sync:
        card = sync_obsidian(rep, name, src, parsed_dir, cfg, preview, result)
        log(f'  [入库] 来源卡 {card}')


def main() -> None:
    from distill import main as run
    raise SystemExit(run({'.dwg', '.dxf'}))


if __name__ == "__main__":
    main()

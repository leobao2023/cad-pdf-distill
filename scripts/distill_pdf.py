"""Design Proposal PDF Visual Distillation Pipeline (Dual Mode: Planning + Interior)
Optimized for RTX 2080 Ti 22GB + Ollama (qwen3-vl:8b / qwen2.5vl:7b) + Obsidian LLM Wiki.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from local_ollama import call_ollama, extract_json_object, resolve_ollama_model
from sync_to_obsidian import safe_name, sha256_file, sync_project

PLANNING_KEYWORDS = (
    "报规", "规划", "总平", "总图", "园区", "冷链", "集配", "产业园", "经济技术指标",
    "容积率", "建筑密度", "绿地率", "日照分析", "竖向", "控规", "城市设计", "修建性详细规划",
    "修建规划", "方案报批", "建筑方案", "综合服务项目", "鸟瞰", "总平面图",
)

INTERIOR_KEYWORDS = (
    "室内", "家装", "软装", "硬装", "精装", "样板房", "平层", "别墅室内", "无主灯",
    "客厅", "主卧", "餐岛", "全屋定制", "室内设计", "装修方案",
)

PAGE_PROMPTS: dict[str, str] = {
    "planning": """你是资深总规划师与建筑方案总监，正在把一份【规划与建筑报规/设计方案 PDF】蒸馏成结构化知识库与 AI 设计规则。
请仔细查看这张方案页面图片（并参考下方提取的 PDF 原生文字层，确保面积、容积率、层高、退线距离、停车位等数字 100% 准确），**严格只输出一个合法的 JSON 对象**，不要输出任何额外说明。

JSON 字段规范如下（全部用简体中文，无内容填 "" 或 []）：
{{
  "page_type": "从以下七选一：项目概况与区位 | 总平面与指标 | 流线与专项分析 | 建筑单体平立剖 | 鸟瞰与效果图 | 景观与节点意向 | 过渡目录页",
  "is_filler": false,
  "space_name": "板块或单体名称，如 总平面、冷链仓储区、综合服务楼、人车货流分析、鸟瞰透视、经济技术指标表；若全局填 综合",
  "summary": "1-2句精准概括这一页传达的核心规划/建筑设计信息",
  "details": {{
    "site_context": "项目区位、周边道路/用地关系、现状条件、上位规划与退线约束",
    "masterplan_layout": "总图功能分区逻辑、轴线关系、建筑朝向与间距、地块集约利用手法",
    "circulation_logistics": "主次出入口位置、人车分流、货运/冷链装卸动线、回车场、消防环道组织",
    "economic_indicators": "页面中出现的精确经济技术指标（用地面积、总建面、计容面积、容积率、建筑密度、绿地率、机动车/货车/非机动车位、各单体面积）",
    "building_architecture": "单体平面功能排布、柱网/层高/层数、立面造型语言、外墙材料与色彩搭配",
    "landscape_specials": "景观节点、竖向标高、日照/消防/海绵城市/绿建/夜景照明等专项策略",
    "report_presentation": "该页在报规文本/规划汇报中的版式结构、图面表达或图表组织亮点",
    "reusable_rules": ["提炼1-3条可跨项目复用的规划/建筑/报规规则，格式：当[地块/业态/审查条件]时 -> 采用[具体布局/指标/表达做法]（效果/原因）"]
  }}
}}

判断提示：
- 若只是纯封面、章节隔断页、纯目录无核心参数或致谢页，page_type 填 "过渡目录页"，is_filler 设为 true。
- 经济技术指标、退距、车位、建筑高度等数字务必核对图中与下方文字层，宁可准确抄录也不要编造。

【本页 PDF 原生文字层参考】：
{pdf_text}
""",
    "interior": """你是资深室内设计总监，正在把一份【室内设计方案 PDF】蒸馏成结构化知识库与 AI 设计规则。
请仔细查看这张方案页面图片（并参考下方提取的 PDF 原生文字层，确保数字、面积、房间名准确），**严格只输出一个合法的 JSON 对象**，不要包含任何多余解释。

JSON 字段规范如下（所有值用简体中文，没有信息的字段填 "" 或 []）：
{{
  "page_type": "从以下六选一：概念概况 | 平面图 | 效果图 | 材质灯光板 | 立面节点 | 过渡目录页",
  "is_filler": false,
  "space_name": "空间名称，如 客厅、客餐厅、主卧、厨房、主卫、玄关、全屋平面；若非单一空间填 综合",
  "summary": "1-2句精准概括这一页传达的核心设计信息",
  "details": {{
    "layout_logic": "如果是平面图/分析页：写清原始痛点、拆改墙体手法、动静/干湿分区、洄游或LDK动线",
    "dimensions_ergonomics": "平面或立面中可读取的关键尺度、净宽、收纳柜体布局逻辑",
    "color_ratio": "如果是效果图/材质板：主色(约60%) / 辅色(约30%) / 点缀色(约10%)及明度冷暖",
    "materials": "地面、墙面、顶面、定制柜、金属、石材/木饰面的具体材质与肌理组合",
    "lighting": "主光/自然光方向、无主灯/磁吸/洗墙灯槽/重点照明手法、色温氛围",
    "ceiling_details": "吊顶形式（平顶/双眼皮/悬浮/留灯槽）、踢脚线/门洞/阴阳角收口做法",
    "furniture_soft": "家具造型风格、软装窗帘地毯绿植搭配语言",
    "reusable_rules": ["提炼1-3条可跨项目复用的设计规则，格式为：当[场景/痛点]时 -> 采用[具体做法]（效果/原因）"]
  }}
}}

判断提示：
- 若只是纯封面、章节隔断页、致谢页且无实质设计信息，page_type 填 "过渡目录页"，is_filler 设为 true。
- 重点提取图中正文字里没写全、但画面能看出的专业设计决策。

【本页 PDF 原生文字层参考】：
{pdf_text}
""",
}

SUMMARY_PROMPTS: dict[str, str] = {
    "planning": """你是资深总规划师与建筑总监。以下是某规划/建筑方案《{project_name}》逐页视觉解析后的结构化记录。
请综合全部页面，提炼出**项目级汇总**，严格只输出一个合法 JSON 对象：

{{
  "style": "项目业态与建筑风格标签（如：冷链物流产业园·现代简约公建）",
  "project_type_area": "项目定位、用地规模与总建筑面积（如：总用地 XX 亩 / XX㎡，总建面 XX㎡）",
  "key_indicators": "汇总精确经济技术指标（容积率、建筑密度、绿地率、机动车/货车位、核心单体面积等）",
  "color_palette": "建筑群整体立面风格、外墙材质组合与色彩基调",
  "one_liner": "一句话精炼总结这套规划方案最值得借鉴的核心亮点（45字以内）",
  "core_strategy": "核心规划思路与『场地条件/业态痛点 -> 总图与单体策略』主线（120字以内）",
  "layout_highlights": [
    "4-6条总平面功能分区、出入口设置、人车货流线、消防与竖向布局亮点，每条末尾标注页码如 (P.08)"
  ],
  "material_lighting_highlights": [
    "4-6条经济指标配比、建筑单体设计、立面材质色彩以及报规文本编排表达亮点，每条末尾标注页码如 (P.22)"
  ],
  "reusable_rules": [
    "4-8条最值得沉淀给 AI 以后做规划/建筑方案或写报规文本时遵循的通用规则，格式：当[业态/场地/报规条件]时 -> [具体可执行的规划布局、指标或文本编排做法]（来源 P.XX）"
  ]
}}

【逐页解析记录】：
{pages_digest}
""",
    "interior": """你是资深室内设计总监。以下是某室内设计方案《{project_name}》逐页视觉解析后的结构化记录。
请综合全部页面，提炼出**项目级汇总**，严格只输出一个合法 JSON 对象：

{{
  "style": "风格标签（如：中古原木、现代极简、法式复古、侘寂风）",
  "project_type_area": "业态与户型面积（如：住宅平层 145㎡ 三室两厅，或商业餐饮 260㎡）",
  "color_palette": "全屋整体色彩基调与主辅点缀配色方案",
  "one_liner": "一句话精炼总结这套方案最值得借鉴的核心亮点（40字以内）",
  "core_strategy": "核心设计理念与『痛点 -> 策略』主线（100字以内）",
  "layout_highlights": [
    "3-5条平面布局与拆改亮点，每条末尾标注页码如 (P.04)"
  ],
  "material_lighting_highlights": [
    "3-5条色彩、材质、吊顶收口与灯光配方亮点，每条末尾标注页码如 (P.09)"
  ],
  "reusable_rules": [
    "3-6条最值得沉淀给 AI 以后做方案时遵循的通用规则，格式：当[户型/风格/痛点]时 -> [具体可执行的平面/材质/灯光做法]（来源 P.XX）"
  ]
}}

【逐页解析记录】：
{pages_digest}
""",
}


def detect_domain(pdf_path: Path, manifest: list[dict[str, Any]], forced_domain: str) -> str:
    if forced_domain in ("planning", "interior"):
        return forced_domain
    sample_text = pdf_path.stem + "\n" + "\n".join(m.get("pdf_text", "") for m in manifest[:10])
    plan_score = sum(2 if kw in pdf_path.stem else 1 for kw in PLANNING_KEYWORDS if kw in sample_text)
    int_score = sum(2 if kw in pdf_path.stem else 1 for kw in INTERIOR_KEYWORDS if kw in sample_text)
    return "planning" if plan_score >= int_score else "interior"


def resize_image_if_needed(src: Path, dst: Path, max_edge: int, quality: int = 88) -> None:
    with Image.open(src) as img:
        img = img.convert("RGB")
        w, h = img.size
        longest = max(w, h)
        if longest > max_edge:
            scale = max_edge / float(longest)
            new_size = (max(1, int(w * scale)), max(1, int(h * scale)))
            img = img.resize(new_size, Image.Resampling.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        img.save(dst, format="JPEG", quality=quality, optimize=True)


def render_pdf_pages(pdf_path: Path, out_dir: Path, cfg: dict[str, Any], *, reuse: bool = False) -> list[dict[str, Any]]:
    render_cfg = cfg["pdf_render"]
    dpi = int(render_cfg.get("render_dpi", 160))
    vlm_max_edge = int(render_cfg.get("vlm_max_edge", 1600))
    obs_max_edge = int(render_cfg.get("obsidian_img_max_edge", 1800))
    obs_quality = int(render_cfg.get("obsidian_jpg_quality", 85))
    min_embed_px = int(render_cfg.get("extract_embedded_min_px", 500))

    pages_dir = out_dir / "pages"
    vlm_dir = out_dir / "vlm_pages"
    obs_dir = out_dir / "obsidian_pages"
    embed_dir = out_dir / "embedded_images"
    for d in (pages_dir, vlm_dir, obs_dir, embed_dir):
        d.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path)
    total = len(doc)
    print(f"[拆页] {pdf_path.name} 共 {total} 页，开始渲染高清页图与提取文字层...", flush=True)

    manifest: list[dict[str, Any]] = []
    seen_xrefs: set[int] = set()
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)

    for idx in range(total):
        page_num = idx + 1
        page = doc[idx]
        text = page.get_text("text").strip()

        raw_jpg = pages_dir / f"p{page_num:03d}.jpg"
        vlm_jpg = vlm_dir / f"p{page_num:03d}.jpg"
        obs_jpg = obs_dir / f"p{page_num:03d}.jpg"

        if not reuse or not raw_jpg.is_file():
            pix = page.get_pixmap(matrix=mat, alpha=False)
            pix.save(str(raw_jpg), jpg_quality=92)
        if not reuse or not vlm_jpg.is_file():
            resize_image_if_needed(raw_jpg, vlm_jpg, max_edge=vlm_max_edge, quality=86)
        if not reuse or not obs_jpg.is_file():
            resize_image_if_needed(raw_jpg, obs_jpg, max_edge=obs_max_edge, quality=obs_quality)

        embed_files: list[str] = []
        if render_cfg.get("extract_embedded_images", False):
            for img_idx, img_info in enumerate(page.get_images(full=True), start=1):
                xref = img_info[0]
                if xref in seen_xrefs:
                    continue
                seen_xrefs.add(xref)
                try:
                    base_img = doc.extract_image(xref)
                    w, h = base_img.get("width", 0), base_img.get("height", 0)
                    if max(w, h) < min_embed_px or min(w, h) < 200:
                        continue
                    ext = base_img.get("ext", "png")
                    out_embed = embed_dir / f"p{page_num:03d}_img{img_idx:02d}.{ext}"
                    if not reuse or not out_embed.is_file():
                        out_embed.write_bytes(base_img["image"])
                    embed_files.append(out_embed.name)
                except Exception:
                    continue

        manifest.append(
            {
                "page": page_num,
                "pdf_text": text,
                "vlm_image": str(vlm_jpg),
                "obsidian_image": str(obs_jpg),
                "embedded_images": embed_files,
            }
        )

    doc.close()
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[拆页完成] 页图目录：{pages_dir}，提取内嵌高清图：{len(list(embed_dir.glob('*')))} 张", flush=True)
    return manifest


def analyze_pages_with_vlm(
    manifest: list[dict[str, Any]],
    out_dir: Path,
    cfg: dict[str, Any],
    model: str,
    domain: str,
    max_pages: int | None = None,
) -> list[dict[str, Any]]:
    ollama_cfg = cfg["ollama"]
    base_url = ollama_cfg["base_url"]
    timeout_sec = int(ollama_cfg.get("request_timeout_sec", 240))
    num_ctx = int(ollama_cfg.get("num_ctx", 8192))
    temperature = float(ollama_cfg.get("temperature", 0.2))
    prompt_tpl = PAGE_PROMPTS[domain]

    cache_dir = out_dir / "page_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    target_pages = manifest[:max_pages] if max_pages else manifest
    results: list[dict[str, Any]] = []
    total = len(target_pages)

    for idx, item in enumerate(target_pages, start=1):
        pno = item["page"]
        cache_file = cache_dir / f"p{pno:03d}.json"
        image = Path(item["vlm_image"])
        digest = sha256_file(image)
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text("utf-8"))
            except ValueError:
                cached = {}
            if (cached.get("domain") == domain and cached.get("model") == model
                    and cached.get("image_sha256") == digest and cached.get("pdf_text") == item["pdf_text"]):
                print(f"[视觉解析] ({idx}/{total}) P.{pno:02d} 命中缓存，跳过", flush=True)
                results.append(cached)
                continue

        pdf_text = item["pdf_text"][:1800] if item["pdf_text"] else "（无原生文字层）"
        prompt = prompt_tpl.format(pdf_text=pdf_text)
        t0 = time.time()
        print(f"[视觉解析] ({idx}/{total}) 正在用 {model} 读取 P.{pno:02d} ...", flush=True)

        try:
            raw_reply = call_ollama(
                base_url=base_url,
                model=model,
                prompt=prompt,
                image_path=image,
                timeout_sec=timeout_sec,
                num_ctx=num_ctx,
                temperature=temperature,
            )
            parsed = extract_json_object(raw_reply)
        except Exception as exc:
            raise RuntimeError(f"P.{pno:02d} 解析失败，重跑时会复用已完成的页面。{exc}") from exc

        page_record = {
            "page": pno,
            "model": model,
            "image_sha256": digest,
            "domain": domain,
            "page_type": parsed.get("page_type", "未分类"),
            "is_filler": bool(parsed.get("is_filler", False)),
            "space_name": parsed.get("space_name", ""),
            "summary": parsed.get("summary", ""),
            "details": parsed.get("details", {}),
            "pdf_text": item["pdf_text"],
            "embedded_images": item["embedded_images"],
        }
        cache_file.write_text(json.dumps(page_record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"  -> 完成 ({time.time() - t0:.1f}s) | {page_record['page_type']} | {page_record['space_name']} | {page_record['summary'][:45]}",
            flush=True,
        )
        results.append(page_record)

    return results


def synthesize_project_summary(
    project_name: str,
    domain: str,
    pages_data: list[dict[str, Any]],
    cfg: dict[str, Any],
    model: str,
) -> dict[str, Any]:
    ollama_cfg = cfg["ollama"]
    digest_lines: list[str] = []
    for p in pages_data:
        if p.get("is_filler"):
            continue
        details_compact = json.dumps(p.get("details", {}), ensure_ascii=False)
        digest_lines.append(
            f"P.{p['page']:02d} [{p.get('page_type')}/{p.get('space_name')}]: {p.get('summary')} | 细节: {details_compact}"
        )
    if not digest_lines:
        excerpts = [f"P.{p['page']:02d} {' '.join(p['pdf_text'].split())[:200]}" for p in pages_data if p.get('pdf_text')]
        print('[汇总] 全部页面被标为过渡页，保留原生文字供核对。', flush=True)
        return {
            'style': cfg['domains'][domain]['label'],
            'one_liner': excerpts[0] if excerpts else '全部页面被标为过渡页，请核对原图。',
            'core_strategy': '请核对逐页记录和原生文字。',
            'layout_highlights': [], 'material_lighting_highlights': [], 'reusable_rules': [],
        }
    digest_text = "\n".join(digest_lines)
    if len(digest_text) > 18000:
        digest_text = digest_text[:18000] + "\n...（其余页面已截断）"

    prompt = SUMMARY_PROMPTS[domain].format(project_name=project_name, pages_digest=digest_text)
    prompt += '\n仅使用记录中有依据的事实、数字和页码。证据不足的字段填空字符串或空数组。'
    print(f"[汇总蒸馏] 正在综合全案 {len(digest_lines)} 页有效内容提炼核心规律...", flush=True)
    try:
        raw_reply = call_ollama(
            base_url=ollama_cfg["base_url"],
            model=model,
            prompt=prompt,
            image_path=None,
            timeout_sec=int(ollama_cfg.get("request_timeout_sec", 240)),
            num_ctx=int(ollama_cfg.get("num_ctx", 8192)),
            temperature=0.25,
        )
        return extract_json_object(raw_reply)
    except Exception as exc:
        raise RuntimeError(f"项目汇总失败，重跑时会复用已完成的页面。{exc}") from exc


def process_single_pdf(
    pdf_path: Path,
    cfg: dict[str, Any],
    domain_arg: str = "auto",
    parse_only: bool = False,
    no_sync: bool = False,
    max_pages: int | None = None,
    *, model: str | None = None, name: str | None = None, run_check: bool = True,
) -> Path:
    project_name = name or safe_name(pdf_path.stem)
    out_dir = Path(cfg["parsed_dir"]) / project_name
    out_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 68)
    print(f"开始处理方案：{project_name}")
    print("=" * 68)

    stamp = out_dir / 'render_cache.json'
    render_key = json.dumps([sha256_file(pdf_path), cfg['pdf_render']], sort_keys=True)
    reuse = stamp.is_file() and stamp.read_text('utf-8') == render_key
    if not reuse:
        stamp.unlink(missing_ok=True)
    manifest = render_pdf_pages(pdf_path, out_dir, cfg, reuse=reuse)
    stamp.write_text(render_key, encoding='utf-8')
    domain = detect_domain(pdf_path, manifest, domain_arg)
    domain_label = cfg["domains"][domain]["label"]
    print(f"[模式识别] 当前模式：{domain_label} ({domain})", flush=True)

    if parse_only:
        meta = {
            "project_name": project_name,
            "domain": domain,
            "original_pdf_path": str(pdf_path.resolve()),
            "page_count": len(manifest),
        }
        (out_dir / "parse_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[仅拆页模式] 已完成高清页图与文字提取，输出目录：{out_dir}")
        return out_dir

    model = model or resolve_ollama_model(cfg)
    print(f"[本地模型] 使用 Ollama 视觉模型：{model}", flush=True)
    pages_data = analyze_pages_with_vlm(manifest, out_dir, cfg, model=model, domain=domain, max_pages=max_pages)
    project_summary = synthesize_project_summary(project_name, domain, pages_data, cfg, model=model)

    distill_result = {
        "project_name": project_name,
        "domain": domain,
        "original_pdf_path": str(pdf_path.resolve()),
        "vision_model": model,
        "page_count": len(manifest),
        "project_summary": project_summary,
        "pages": pages_data,
    }
    if cfg.get('batch_name'):
        distill_result['batch_name'] = cfg['batch_name']
    result_path = out_dir / "distill_result.json"
    result_path.write_text(json.dumps(distill_result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[蒸馏结果已保存] {result_path}", flush=True)

    if not no_sync:
        sync_project(out_dir, cfg, run_check=run_check)

    return out_dir


def main() -> None:
    from distill import main as run
    raise SystemExit(run({'.pdf'}))


if __name__ == "__main__":
    main()

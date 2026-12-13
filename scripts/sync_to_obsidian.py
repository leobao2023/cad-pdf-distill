r"""Sync distilled planning/architecture or interior design PDF outputs into
Obsidian vault (F:\刘宝的知识库) following AGENTS.md and wiki_check.py rules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any


FIELD_LABELS_BY_DOMAIN: dict[str, list[tuple[str, str]]] = {
    "planning": [
        ("site_context", "区位条件与上位规划约束"),
        ("masterplan_layout", "总图功能分区与空间轴线"),
        ("circulation_logistics", "出入口、人车分流与货流/消防流线"),
        ("economic_indicators", "经济技术指标与面积/车位配比"),
        ("building_architecture", "建筑单体平面、层高柱网与立面造型材质"),
        ("landscape_specials", "景观绿化、竖向、日照/消防/海绵等专项分析"),
        ("report_presentation", "报规文本章节结构与图纸表达手法"),
        ("reusable_rules", "可复用规划/设计规则（条件→策略）"),
    ],
    "interior": [
        ("layout_logic", "平面改造与动线逻辑"),
        ("dimensions_ergonomics", "尺度与收纳要点"),
        ("color_ratio", "色彩配比（主/辅/点缀）"),
        ("materials", "材质搭配清单（地/墙/顶/柜/金属/石材）"),
        ("lighting", "灯光层次与氛围"),
        ("ceiling_details", "吊顶与收口做法"),
        ("furniture_soft", "软装与造型语言"),
        ("reusable_rules", "可复用设计手法（痛点→策略）"),
    ],
}

KEPT_PAGE_TYPES_BY_DOMAIN: dict[str, set[str]] = {
    "planning": {
        "项目概况与区位",
        "总平面与指标",
        "流线与专项分析",
        "建筑单体平立剖",
        "鸟瞰与效果图",
        "景观与节点意向",
    },
    "interior": {"平面图", "效果图", "材质灯光板", "立面节点", "概念概况"},
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "｜", name).strip()
    return re.sub(r"\s+", " ", cleaned)


def load_config(config_path: Path) -> dict[str, Any]:
    return json.loads(config_path.read_text("utf-8"))


def get_domain_cfg(cfg: dict[str, Any], domain: str) -> dict[str, str]:
    domains = cfg.get("domains", {})
    if domain in domains:
        return domains[domain]
    return domains["interior"]


def ensure_vault_dirs(vault: Path, cfg: dict[str, Any], domain: str) -> tuple[Path, Path, Path]:
    dcfg = get_domain_cfg(cfg, domain)
    articles_dir = vault / dcfg["articles_subdir"]
    assets_dir = vault / dcfg["assets_subdir"]
    sources_dir = vault / cfg["obsidian_sources_subdir"]
    articles_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)
    sources_dir.mkdir(parents=True, exist_ok=True)
    return articles_dir, assets_dir, sources_dir


def copy_selected_images(
    project_parsed_dir: Path,
    vault_assets_project_dir: Path,
    pages_data: list[dict[str, Any]],
    domain: str,
) -> dict[int, str]:
    vault_assets_project_dir.mkdir(parents=True, exist_ok=True)
    kept_types = KEPT_PAGE_TYPES_BY_DOMAIN.get(domain, KEPT_PAGE_TYPES_BY_DOMAIN["interior"])
    page_to_rel_asset: dict[int, str] = {}

    for p in pages_data:
        page_num = p["page"]
        page_type = p.get("page_type", "")
        if page_type not in kept_types and p.get("is_filler", False):
            continue
        src_img = project_parsed_dir / "obsidian_pages" / f"p{page_num:03d}.jpg"
        if not src_img.is_file():
            src_img = project_parsed_dir / "pages" / f"p{page_num:03d}.jpg"
        if src_img.is_file():
            dst_name = f"p{page_num:03d}_{safe_name(page_type or '页面')}.jpg"
            dst_img = vault_assets_project_dir / dst_name
            shutil.copy2(src_img, dst_img)
            page_to_rel_asset[page_num] = dst_name

    return page_to_rel_asset


def build_raw_article_md(
    project_name: str,
    domain: str,
    domain_label: str,
    summary: dict[str, Any],
    pages_data: list[dict[str, Any]],
    asset_rel_prefix: str,
    page_to_asset: dict[int, str],
    original_pdf_path: str,
    today: str,
) -> str:
    field_labels = FIELD_LABELS_BY_DOMAIN.get(domain, FIELD_LABELS_BY_DOMAIN["interior"])

    lines: list[str] = [
        "---",
        f'title: "{project_name}（{domain_label}解析原文）"',
        f"compiled: {today}",
        f'domain: "{domain}"',
        f'original_pdf: "{original_pdf_path.replace(chr(92), "/")}"',
        f"tags: [{domain_label}, 原始解析稿]",
        "---",
        "",
        f"# {project_name} — {domain_label}图文解析原文",
        "",
        f"- **原始 PDF 存档位置**：`{original_pdf_path}`",
        f"- **蒸馏解析日期**：{today}",
        f"- **总页数**：{len(pages_data)} 页",
        "",
        "## 一、项目概览（汇总提取）",
        "",
    ]

    if domain == "planning":
        lines.extend(
            [
                f"- **项目类型 / 业态定位**：{summary.get('style', '待补充')}",
                f"- **用地与建设规模**：{summary.get('project_type_area', '待补充')}",
                f"- **关键经济技术指标**：{summary.get('key_indicators', '待补充')}",
                f"- **建筑风貌与色彩材质**：{summary.get('color_palette', '待补充')}",
                f"- **核心规划思路 / 痛点解法**：{summary.get('core_strategy', '待补充')}",
            ]
        )
    else:
        lines.extend(
            [
                f"- **设计风格**：{summary.get('style', '待补充')}",
                f"- **空间类型 / 户型面积**：{summary.get('project_type_area', '待补充')}",
                f"- **整体色系与基调**：{summary.get('color_palette', '待补充')}",
                f"- **核心设计理念 / 痛点解法**：{summary.get('core_strategy', '待补充')}",
            ]
        )

    lines.extend(["", "## 二、逐页图文拆解", ""])

    for p in pages_data:
        pno = p["page"]
        ptype = p.get("page_type", "未分类")
        space = p.get("space_name", "")
        heading_extra = f" · {space}" if space else ""
        lines.append(f"### P.{pno:02d} [{ptype}{heading_extra}]")
        lines.append("")
        if pno in page_to_asset:
            lines.append(f"![[{asset_rel_prefix}/{page_to_asset[pno]}|720]]")
            lines.append("")

        if p.get("summary"):
            lines.append(f"**核心提炼**：{p['summary']}")
            lines.append("")

        details = p.get("details", {})
        if isinstance(details, dict):
            for key, label in field_labels:
                val = details.get(key)
                if val and str(val).strip() not in ("", "无", "不适用", "N/A", "[]"):
                    if isinstance(val, list):
                        val_str = "；".join(str(x) for x in val if str(x).strip())
                    else:
                        val_str = str(val).strip()
                    if val_str:
                        lines.append(f"- **{label}**：{val_str}")
            lines.append("")

        raw_text = (p.get("pdf_text") or "").strip()
        if raw_text:
            clipped = raw_text if len(raw_text) <= 900 else raw_text[:900] + "…"
            lines.append("> [!quote]- PDF 原生文字层摘录")
            for tline in clipped.splitlines():
                lines.append(f"> {tline}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def build_source_card_md(
    project_name: str,
    domain: str,
    dcfg: dict[str, str],
    summary: dict[str, Any],
    pages_data: list[dict[str, Any]],
    source_rel_path: str,
    source_sha256: str,
    asset_rel_prefix: str,
    page_to_asset: dict[int, str],
    today: str,
) -> str:
    domain_label = dcfg["label"]
    style = summary.get("style", domain_label)
    source_stem_no_ext = source_rel_path[:-3] if source_rel_path.endswith(".md") else source_rel_path

    if domain == "planning":
        card_title = f"规划方案｜{project_name}"
        key_primary = [p["page"] for p in pages_data if p.get("page_type") in ("总平面与指标", "流线与专项分析")][:4]
        key_secondary = [p["page"] for p in pages_data if p.get("page_type") in ("鸟瞰与效果图", "建筑单体平立剖")][:4]
        sec1_title = "## 总平面布局与流线策略"
        sec2_title = "## 经济技术指标、建筑风貌与报规表达"
        related_line = (
            "[[wiki/design/规划与建筑方案规范库/04_标杆规划方案索引|标杆规划方案索引]] · "
            "[[wiki/design/规划与建筑方案规范库/01_总图布局与流线组织|总图布局与流线组织]] · "
            "[[wiki/design/规划与建筑方案规范库/02_经济指标与单体建筑做法|经济指标与单体建筑做法]] · "
            "[[wiki/design/建筑设计参考库|建筑设计参考库]]"
        )
        usage_text = (
            f"适用于参考 **{style}** 类项目的总平面功能分区、物流/人车流线组织、经济技术指标配比、建筑立面风貌及报规文本编排方式，"
            f"供日常查阅与 AI 在做规划布局、单体方案或编写报规文本/汇报 PPT 时调阅。[[{source_stem_no_ext}|查看完整逐页解析原文]]"
        )
    else:
        card_title = f"室内方案｜{project_name}"
        key_primary = [p["page"] for p in pages_data if p.get("page_type") == "平面图"][:3]
        key_secondary = [p["page"] for p in pages_data if p.get("page_type") == "效果图"][:4]
        sec1_title = "## 平面布局与改造手法"
        sec2_title = "## 色彩、材质与灯光配方"
        related_line = (
            "[[wiki/design/室内设计实战规范库/04_标杆方案索引|室内标杆方案索引]] · "
            "[[wiki/design/室内设计实战规范库/01_平面布局与拆改手法|平面布局与拆改手法]] · "
            "[[wiki/design/室内设计实战规范库/02_色彩材质与灯光配方|色彩材质与灯光配方]] · "
            "[[wiki/design/建筑设计参考库|建筑设计参考库]]"
        )
        spaces = sorted(
            {
                p.get("space_name", "").strip()
                for p in pages_data
                if p.get("space_name") and p.get("space_name").strip() not in ("无", "其他", "过渡页")
            }
        )
        spaces_str = "、".join(spaces) if spaces else "综合空间"
        usage_text = (
            f"适用于参考 **{style}** 风格（覆盖空间：{spaces_str}）的平面布局改建、色彩材质搭配与灯光氛围落地，"
            f"以及供 AI 在出平面思路、配材渲染或写设计说明时按需调阅。[[{source_stem_no_ext}|查看完整逐页解析原文]]"
        )

    layout_bullets = summary.get("layout_highlights") or []
    material_bullets = summary.get("material_lighting_highlights") or []
    rule_bullets = summary.get("reusable_rules") or []

    first_tag = safe_name(str(style).split("、")[0].split("/")[0].split(" ")[0]) if style else domain_label
    sub_category = summary.get("sub_category") or first_tag
    lines: list[str] = [
        "---",
        f'title: "{card_title}"',
        f"aliases: [{project_name}]",
        f'source_path: "{source_rel_path}"',
        f'source_sha256: "{source_sha256}"',
        f"compiled: {today}",
        f'category: "{domain_label}"',
        f'sub_category: "{sub_category}"',
        f'domain: "{domain}"',
        f'style: "{style}"',
        f'area: "{summary.get("project_type_area", "待补充")}"',
        f"tags: [来源, {domain_label}, {safe_name(sub_category)}, {first_tag}]",
        "---",
        "",
        f"# {card_title}",
        "",
        f"{summary.get('one_liner') or summary.get('core_strategy') or '由方案 PDF 视觉蒸馏生成的结构化案例卡。'}",
        "",
        "## 用途",
        "",
        usage_text,
        "",
        "## 关键图例速览",
        "",
    ]

    preview_pages = key_primary + key_secondary
    if not preview_pages:
        preview_pages = list(page_to_asset.keys())[:6]

    if preview_pages:
        for pno in preview_pages:
            if pno in page_to_asset:
                lines.append(f"![[{asset_rel_prefix}/{page_to_asset[pno]}|560]]")
        lines.append("")
    else:
        lines.append("（本方案暂无可预览配图）")
        lines.append("")

    if domain == "planning" and summary.get("key_indicators"):
        lines.extend(["## 核心经济技术指标", "", f"- {summary['key_indicators']}", ""])

    lines.extend([sec1_title, ""])
    if layout_bullets:
        for item in layout_bullets:
            lines.append(f"- {item}")
    else:
        lines.append("- 待结合原始总图/平面图进一步补充核对。")
    lines.append("")

    lines.extend([sec2_title, ""])
    if material_bullets:
        for item in material_bullets:
            lines.append(f"- {item}")
    else:
        lines.append(f"- 整体风貌与材质基调：{summary.get('color_palette', '待补充')}")
    lines.append("")

    lines.extend(["## 可沉淀给 AI 的设计规则（条件 → 策略）", ""])
    if rule_bullets:
        for item in rule_bullets:
            lines.append(f"- {item}")
    else:
        lines.append("- 待人工或 Agent 二次精炼后合入对应实战规范库。")
    lines.append("")

    lines.extend(
        [
            "## 适用条件",
            "",
            f"- 案例定位与规模：{summary.get('project_type_area', '待补充')}；复用时需结合新项目地块条件、控规指标、消防间距与当地报规审查要求调整。",
            "- 图中经济技术指标、退线距离、消防与工艺参数仅供方案参考，正式报规与施工前须按最新规范与专业复核。",
            "",
            "## 原文",
            "",
            f"[[{source_stem_no_ext}|打开 {project_name} 逐页图文解析原文]]",
            "",
            "## 相关页面",
            "",
            related_line,
            "",
        ]
    )

    return "\n".join(lines)


def update_wiki_index(vault: Path, source_card_stem: str, category_label: str, summary_text: str,
                      *, section: str = '方案 PDF', sources: str = 'wiki/sources') -> None:
    index_path = vault / "wiki" / "index.md"
    content = index_path.read_text('utf-8') if index_path.is_file() else '# 分类索引\n'
    link_token = f"[[{source_card_stem}]]"
    full_link_token = f"[[{sources}/{source_card_stem}]]"

    clean_summary = summary_text.replace("\n", " ").replace("|", "／").strip()
    if len(clean_summary) > 90:
        clean_summary = clean_summary[:89] + "…"
    new_row = f"| {full_link_token} | {category_label} | {clean_summary} |"
    lines = content.splitlines()
    previous = next((i for i, line in enumerate(lines) if line.startswith('|')
                     and (full_link_token in line or (sources == 'wiki/sources' and link_token in line))), None)
    if previous is not None:
        lines[previous] = new_row
    else:
        if '## 来源摘要' not in lines:
            lines += ['', '## 来源摘要']
        start = lines.index('## 来源摘要') + 1
        end = next((i for i in range(start, len(lines)) if lines[i].startswith('## ')), len(lines))
        heading = '### ' + section
        if heading not in lines[start:end]:
            lines[end:end] = ['', heading, '', '| 来源卡 | 分类 | 摘要 |', '| --- | --- | --- |', new_row, '']
        else:
            pos = lines.index(heading, start, end) + 1
            while pos < end and not lines[pos].startswith(('#', '|')):
                pos += 1
            if pos == end or not lines[pos].startswith('|'):
                lines[pos:pos] = ['| 来源卡 | 分类 | 摘要 |', '| --- | --- | --- |', '']
                pos += 2
            else:
                while pos < end and lines[pos].startswith('|'):
                    pos += 1
            lines.insert(pos, new_row)
    updated = '\n'.join(lines) + '\n'
    if updated != content:
        index_path.write_text(updated, encoding='utf-8')


def add_to_batch(vault: Path, batch: str, card: Path) -> None:
    """每份资料入库时就把来源卡加入批次，途中退出也能查看进度。"""
    folder = vault / 'wiki' / '蒸馏批次'
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / f'{batch}.md'
    link = f'[[{card.relative_to(vault).with_suffix("").as_posix()}]]'
    if page.exists():
        text = page.read_text('utf-8')
    else:
        text = (f'---\ntitle: "{batch}"\ntags: [蒸馏批次]\n---\n\n# {batch}\n\n'
                '[[wiki/index|分类索引]]\n\n## 已入库资料\n')
    if link not in text:
        text = text.rstrip() + '\n\n- ' + link + '\n'
        temp = page.with_suffix('.tmp')
        temp.write_text(text, encoding='utf-8')
        temp.replace(page)
    count = text.count('\n- [[')
    update_wiki_index(vault, batch, '蒸馏批次', f'已收录 {count} 份资料',
                      section='蒸馏批次', sources='wiki/蒸馏批次')


def update_case_index(
    vault: Path,
    dcfg: dict[str, str],
    project_name: str,
    source_card_stem: str,
    summary: dict[str, Any],
    today: str,
) -> None:
    case_index_path = vault / dcfg["playbook_dir"] / dcfg["case_index_file"]
    if not case_index_path.is_file():
        return
    content = case_index_path.read_text("utf-8-sig")
    if f"[[wiki/sources/{source_card_stem}" in content or f"[[{source_card_stem}]]" in content:
        return
    style = str(summary.get("style", "待补充")).replace("|", "／")
    area = str(summary.get("project_type_area", "待补充")).replace("|", "／")
    core = str(summary.get("one_liner") or summary.get("core_strategy") or "已蒸馏入库").replace("\n", " ").replace("|", "／")
    if len(core) > 60:
        core = core[:59] + "…"
    row = f"| [[wiki/sources/{source_card_stem}\\|{project_name}]] | {style} | {area} | {core} | {today} |\n"
    content = content.rstrip() + "\n" + row
    case_index_path.write_text(content, encoding="utf-8")


def append_wiki_log(
    vault: Path,
    domain_label: str,
    dcfg: dict[str, str],
    project_name: str,
    source_rel_path: str,
    source_card_stem: str,
    source_sha256: str,
    today: str,
) -> None:
    log_path = vault / "wiki" / "log.md"
    if not log_path.is_file():
        return
    content = log_path.read_text("utf-8-sig")
    marker = f"[[wiki/sources/{source_card_stem}|"
    if marker in content and source_sha256[:12] in content:
        return
    source_stem_no_ext = source_rel_path[:-3] if source_rel_path.endswith(".md") else source_rel_path
    case_index_link = f"{dcfg['playbook_dir']}/{dcfg['case_index_file'][:-3]}"
    entry = (
        f"\n## {today} · 蒸馏{domain_label}：{project_name}\n\n"
        f"- 归档图文解析原文 [[{source_stem_no_ext}|{project_name}解析原文]]，建立 [[wiki/sources/{source_card_stem}|方案来源卡]]（SHA-256: `{source_sha256[:12]}…`），精选高清图已存入 `{dcfg['assets_subdir']}/`。\n"
        f"- 同步更新 [[wiki/index|分类索引]] 与 [[{case_index_link}|标杆方案索引]]。\n"
    )
    log_path.write_text(content.rstrip() + "\n" + entry, encoding="utf-8")


def sync_project(project_parsed_dir: Path, cfg: dict[str, Any], run_check: bool = True) -> dict[str, str]:
    result_json_path = project_parsed_dir / "distill_result.json"
    if not result_json_path.is_file():
        raise FileNotFoundError(f"找不到蒸馏结果文件：{result_json_path}")

    data = json.loads(result_json_path.read_text("utf-8"))
    domain = data.get("domain", "interior")
    dcfg = get_domain_cfg(cfg, domain)
    project_name = safe_name(data["project_name"])
    batch = safe_name(data.get('batch_name', ''))
    if batch:
        project_name = f'{batch}｜{project_name}'
    summary = data.get("project_summary", {})
    pages_data = data.get("pages", [])
    original_pdf_path = data.get("original_pdf_path", "")
    today = date.today().isoformat()

    vault = Path(cfg["obsidian_vault"])
    articles_dir, assets_dir, sources_dir = ensure_vault_dirs(vault, cfg, domain)

    asset_project_dir = assets_dir / project_name
    asset_rel_prefix = f"{dcfg['assets_subdir']}/{project_name}"
    page_to_asset = copy_selected_images(project_parsed_dir, asset_project_dir, pages_data, domain)

    raw_article_filename = f"{project_name}_解析原文.md"
    raw_article_path = articles_dir / raw_article_filename
    raw_article_rel = f"{dcfg['articles_subdir']}/{raw_article_filename}"

    raw_md = build_raw_article_md(
        project_name=project_name,
        domain=domain,
        domain_label=dcfg["label"],
        summary=summary,
        pages_data=pages_data,
        asset_rel_prefix=asset_rel_prefix,
        page_to_asset=page_to_asset,
        original_pdf_path=original_pdf_path,
        today=today,
    )
    raw_article_path.write_text(raw_md, encoding="utf-8")
    digest = sha256_file(raw_article_path)

    source_card_stem = f"{dcfg['source_prefix']}{project_name}"
    source_card_path = sources_dir / f"{source_card_stem}.md"
    source_md = build_source_card_md(
        project_name=project_name,
        domain=domain,
        dcfg=dcfg,
        summary=summary,
        pages_data=pages_data,
        source_rel_path=raw_article_rel,
        source_sha256=digest,
        asset_rel_prefix=asset_rel_prefix,
        page_to_asset=page_to_asset,
        today=today,
    )
    source_card_path.write_text(source_md, encoding="utf-8")

    summary_line = (
        summary.get("one_liner")
        or summary.get("core_strategy")
        or f"{summary.get('style', dcfg['label'])}方案，含图纸与效果图蒸馏记录。"
    )
    update_wiki_index(vault, source_card_stem, dcfg["label"], summary_line)
    update_case_index(vault, dcfg, project_name, source_card_stem, summary, today)
    append_wiki_log(vault, dcfg["label"], dcfg, project_name, raw_article_rel, source_card_stem, digest, today)
    if batch:
        add_to_batch(vault, batch, source_card_path)

    print(f"[Obsidian 同步完成] 类型：{dcfg['label']} ({domain})")
    print(f"[Obsidian 同步完成] 来源卡：{source_card_path}")
    print(f"[Obsidian 同步完成] 解析原文：{raw_article_path}")
    print(f"[Obsidian 同步完成] 附件图片：{asset_project_dir}（{len(page_to_asset)} 张）")

    if run_check:
        checker = vault / "tools" / "wiki_check.py"
        if checker.is_file():
            print("\n[巡检] 运行知识库 wiki_check.py ...")
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", str(checker)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            print(proc.stdout.strip())
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr)

    return {
        "raw_article": str(raw_article_path),
        "source_card": str(source_card_path),
        "assets_dir": str(asset_project_dir),
        "sha256": digest,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="将已解析的规划/室内设计方案同步写入刘宝的 Obsidian 知识库")
    parser.add_argument("parsed_dir", type=Path, help="单个方案的解析输出目录（含 distill_result.json）")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config.json",
        help="配置文件路径",
    )
    parser.add_argument("--no-check", action="store_true", help="跳过 wiki_check.py 巡检")
    args = parser.parse_args()

    cfg = load_config(args.config)
    sync_project(args.parsed_dir, cfg, run_check=not args.no_check)


if __name__ == "__main__":
    main()

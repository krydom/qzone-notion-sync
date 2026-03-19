"""
AI content analyzer using Claude Code CLI.
Generates titles, categories, and tags for QQ Zone posts.
Supports image analysis via Claude's Read tool.
Categories and tags are loaded from categories.json and tags.json.
"""
import logging
import os
import re
import shutil
import subprocess
import tempfile
from typing import Optional

import httpx

import config

logger = logging.getLogger(__name__)

BATCH_SIZE = 5


def _find_claude_cli() -> Optional[str]:
    if config.CLAUDE_CLI_PATH:
        return config.CLAUDE_CLI_PATH
    path = shutil.which("claude")
    if path:
        return path
    return None


def _download_first_image(post: dict, tmp_dir: str, index: int) -> Optional[str]:
    images = post.get("images", [])
    if not images:
        return None
    url = images[0]
    if not url or not url.startswith("http"):
        return None
    try:
        ext = ".jpg"
        for e in (".png", ".gif", ".webp", ".jpeg"):
            if e in url.lower():
                ext = e
                break
        filepath = os.path.join(tmp_dir, f"post_{index}{ext}")
        resp = httpx.get(url, timeout=15, follow_redirects=True, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://user.qzone.qq.com/",
        })
        resp.raise_for_status()
        if len(resp.content) < 500:
            return None
        with open(filepath, "wb") as f:
            f.write(resp.content)
        return filepath
    except Exception as e:
        logger.debug(f"Failed to download image: {e}")
        return None


def _build_batch_prompt(posts: list[dict], image_paths: dict[int, str]) -> str:
    categories = config.CATEGORIES
    tags = config.TAGS
    default_cat = config.DEFAULT_CATEGORY

    cat_count = len(categories)
    cat_lines = [f"- {name}: {desc}" for name, desc in categories.items()]
    tag_lines = [f"- {name}: {desc}" for name, desc in tags.items()]

    cat_names = "|".join(categories.keys())
    tag_names = ",".join(tags.keys())

    lines = [
        "请分析以下多条QQ空间内容，为每条生成标题、分类和标签。",
        "请结合文字内容和图片（如果有提供图片路径，请先读取图片再分析）来判断。\n",
        f"分类规则（{cat_count}选一）：",
        *cat_lines,
        "",
    ]

    if tag_lines:
        lines += [
            "标签规则（可多选，符合条件就加，不符合就不加）：",
            *tag_lines,
            "如果没有匹配的标签，输出'无'\n",
        ]

    lines += [
        "标题要求：不超过15个中文字符，概括核心内容。如果是日志类型（已有标题），不需要生成标题。\n",
        "请严格按以下格式输出，每条一组，用 --- 分隔：",
        "ID: <编号>",
        "标题: <标题文字或'无'>",
        f"分类: <{cat_names}>",
    ]

    if tags:
        lines.append(f"标签: <{tag_names} 或 '无'>")

    lines += ["---\n", "以下是需要分析的内容：\n"]

    for i, post in enumerate(posts):
        content = post.get("content", "").strip()[:300]
        post_type = post.get("type", "emotion")
        lines.append(f"【第{i + 1}条】类型: {'说说' if post_type == 'emotion' else '日志'}")
        if post_type == "blog" and post.get("title"):
            lines.append(f"原标题: {post['title']}")
            lines.append("（日志已有标题，标题输出'无'即可）")
        lines.append(f"内容: {content}")
        if i in image_paths:
            lines.append(f"图片: 请读取文件 {image_paths[i]} 来查看这条内容的配图")
        else:
            num_images = len(post.get("images", []))
            if num_images > 0:
                lines.append(f"（有{num_images}张图片但未能下载）")
        lines.append("")

    return "\n".join(lines)


def _parse_batch_output(output: str, posts: list[dict]) -> dict[str, dict]:
    valid_categories = set(config.CATEGORIES.keys())
    valid_tags = set(config.TAGS.keys())
    default_cat = config.DEFAULT_CATEGORY
    results = {}
    blocks = re.split(r"-{3,}", output)

    for block in blocks:
        block = block.strip()
        if not block:
            continue
        id_match = re.search(r"ID[:：]\s*(\d+)", block)
        if not id_match:
            continue
        idx = int(id_match.group(1)) - 1
        if idx < 0 or idx >= len(posts):
            continue

        post = posts[idx]
        post_id = post["id"]
        post_type = post.get("type", "emotion")
        result = {"title": None, "category": default_cat, "tags": []}

        title_match = re.search(r"标题[:：]\s*(.+)", block)
        if title_match and post_type != "blog":
            title = title_match.group(1).strip().strip("\"'""''《》「」")
            if title and title != "无" and len(title) <= 30:
                result["title"] = title
            elif title and title != "无":
                result["title"] = title[:30]

        cat_match = re.search(r"分类[:：]\s*(.+)", block)
        if cat_match:
            category = cat_match.group(1).strip()
            if category in valid_categories:
                result["category"] = category
            else:
                for valid in valid_categories:
                    if valid in category:
                        result["category"] = valid
                        break

        tag_match = re.search(r"标签[:：]\s*(.+)", block)
        if tag_match:
            tag_str = tag_match.group(1).strip()
            if tag_str != "无":
                parsed = [t.strip() for t in re.split(r"[,，、\s]+", tag_str)]
                result["tags"] = [t for t in parsed if t in valid_tags]

        results[post_id] = result
    return results


def _process_batch(claude_bin: str, posts: list[dict], image_paths: dict[int, str]) -> dict[str, dict]:
    prompt = _build_batch_prompt(posts, image_paths)
    has_images = len(image_paths) > 0
    try:
        cmd = [claude_bin, "-p"]
        if has_images:
            cmd.extend(["--allowedTools", "Read", "--max-turns", "15"])
        else:
            cmd.extend(["--max-turns", "1"])
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            logger.warning(f"claude CLI error: {proc.returncode} | {proc.stderr.strip()[:200]}")
            return {}
        return _parse_batch_output(proc.stdout.strip(), posts)
    except subprocess.TimeoutExpired:
        logger.warning(f"claude CLI timeout (180s), skipping batch of {len(posts)}")
    except FileNotFoundError:
        logger.warning(f"claude CLI not found: {claude_bin}")
    except Exception as e:
        logger.warning(f"AI analysis failed: {e}")
    return {}


def enrich_posts_batch(posts: list[dict]) -> dict[str, dict]:
    claude_bin = _find_claude_cli()
    if not claude_bin:
        logger.info("Claude CLI not found, skipping AI analysis")
        return {}
    targets = [p for p in posts if p.get("content", "").strip()]
    if not targets:
        return {}

    emotions = sum(1 for p in targets if p.get("type") == "emotion")
    blogs = sum(1 for p in targets if p.get("type") == "blog")
    has_images = sum(1 for p in targets if p.get("images"))
    total_batches = (len(targets) + BATCH_SIZE - 1) // BATCH_SIZE

    logger.info(
        f"🤖 AI analysis: {emotions} emotions + {blogs} blogs "
        f"({has_images} with images), {total_batches} batches"
    )

    results = {}
    tmp_dir = tempfile.mkdtemp(prefix="qzone_ai_")

    try:
        for batch_idx in range(0, len(targets), BATCH_SIZE):
            batch = targets[batch_idx:batch_idx + BATCH_SIZE]
            batch_num = batch_idx // BATCH_SIZE + 1
            logger.info(f"  📦 Batch {batch_num}/{total_batches} ({len(batch)} posts)...")

            image_paths = {}
            for i, post in enumerate(batch):
                img_path = _download_first_image(post, tmp_dir, batch_idx + i)
                if img_path:
                    image_paths[i] = img_path
            if image_paths:
                logger.info(f"     📷 Downloaded {len(image_paths)} images")

            batch_results = _process_batch(claude_bin, batch, image_paths)
            results.update(batch_results)
            logger.info(f"  ✅ Batch {batch_num} done: {len(batch_results)}/{len(batch)}")

            for path in image_paths.values():
                try:
                    os.unlink(path)
                except OSError:
                    pass
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    default_cat = config.DEFAULT_CATEGORY
    for post in targets:
        if post["id"] not in results:
            results[post["id"]] = {"title": None, "category": default_cat, "tags": []}

    title_count = sum(1 for r in results.values() if r.get("title"))
    tag_count = sum(1 for r in results.values() if r.get("tags"))
    cat_counts = {}
    for r in results.values():
        cat = r.get("category", default_cat)
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    cat_summary = " | ".join(f"{k}:{v}" for k, v in sorted(cat_counts.items()))
    logger.info(f"🤖 Done: {title_count} titles | {tag_count} tagged | [{cat_summary}]")

    return results

"""
Notion writer module.
Converts QQ Zone posts into Notion Database pages.
Property names and structure are loaded from notion_properties.json.
"""
import hashlib
import logging
from datetime import datetime
from typing import Optional

from notion_client import Client

import config

logger = logging.getLogger(__name__)


class NotionWriter:

    def __init__(self):
        self.client = Client(auth=config.NOTION_TOKEN)
        self.database_id = config.NOTION_DATABASE_ID
        self.ai_data: dict[str, dict] = {}
        self.props = config.NOTION_PROPERTIES

    def set_ai_data(self, data: dict[str, dict]):
        self.ai_data = data

    def write_post(self, post: dict) -> Optional[str]:
        try:
            title = self._build_title(post)
            category = self._get_category(post)
            tags = self._get_tags(post)
            slug = self._build_slug(post)
            p = self.props

            properties = {
                p.get("title", "title"): {
                    "title": [{"text": {"content": title[:100]}}]
                },
                p["date"]: {
                    "date": {"start": self._format_notion_date(post["created_time"])}
                },
                p["category"]: {"select": {"name": category}},
                p["slug"]: {
                    "rich_text": [{"text": {"content": slug}}]
                },
            }

            # Optional type property (e.g., NotionNext "Post")
            type_cfg = p.get("type")
            if type_cfg and isinstance(type_cfg, dict):
                properties[type_cfg["property"]] = {"select": {"name": type_cfg["value"]}}

            # Optional status property
            status_cfg = p.get("status")
            if status_cfg and isinstance(status_cfg, dict):
                properties[status_cfg["property"]] = {"select": {"name": status_cfg["value"]}}

            # Tags (multi-select)
            if tags and p.get("tags"):
                properties[p["tags"]] = {"multi_select": [{"name": t} for t in tags]}

            # Summary (empty by default)
            if p.get("summary"):
                properties[p["summary"]] = {"rich_text": [{"text": {"content": ""}}]}

            children = self._build_content_blocks(post)

            response = self.client.pages.create(
                parent={"database_id": self.database_id},
                properties=properties,
                children=children,
            )
            page_id = response["id"]
            logger.info(f"✅ Written to Notion: {title[:30]}... (page={page_id})")
            return page_id

        except Exception as e:
            logger.error(f"❌ Notion write failed (id={post.get('id')}): {e}")
            return None

    def _build_title(self, post: dict) -> str:
        if post["type"] == "blog" and post.get("title"):
            return post["title"]
        ai = self.ai_data.get(post.get("id", ""), {})
        if ai.get("title"):
            return ai["title"]
        content = post.get("content", "").strip()
        if content:
            t = content[:30]
            return t + "..." if len(content) > 30 else t
        return f"QZone {post.get('created_time', '')}"

    def _get_category(self, post: dict) -> str:
        ai = self.ai_data.get(post.get("id", ""), {})
        return ai.get("category", config.DEFAULT_CATEGORY)

    def _get_tags(self, post: dict) -> list[str]:
        ai = self.ai_data.get(post.get("id", ""), {})
        return ai.get("tags", [])

    @staticmethod
    def _build_slug(post: dict) -> str:
        ts = post.get("timestamp", 0)
        if ts:
            date_str = datetime.fromtimestamp(ts).strftime("%Y%m%d")
        else:
            date_str = "00000000"
        post_id = post.get("id", "unknown")
        short_id = hashlib.md5(post_id.encode()).hexdigest()[:8]
        return f"qzone-{date_str}-{short_id}"

    def _build_content_blocks(self, post: dict) -> list[dict]:
        blocks = []

        meta_text = f"📅 {post['created_time']}"
        if post["type"] == "emotion":
            meta_text += " · 说说"
        elif post["type"] == "blog":
            meta_text += " · 日志"
        blocks.append(self._callout_block(meta_text, "📌"))

        content = post.get("content", "").strip()
        if content:
            for para in content.split("\n"):
                para = para.strip()
                if para:
                    for chunk in self._chunk_text(para, 2000):
                        blocks.append(self._paragraph_block(chunk))
                else:
                    blocks.append(self._paragraph_block(""))

        if post.get("forward"):
            fwd = post["forward"]
            blocks.append(self._divider_block())
            blocks.append(self._quote_block(f"🔁 @{fwd['nick']}:\n{fwd['content']}"))

        if post.get("images"):
            blocks.append(self._divider_block())
            for img_url in post["images"]:
                blocks.append(self._image_block(img_url))

        if post.get("videos"):
            blocks.append(self._divider_block())
            for vid in post["videos"][:5]:
                if vid.get("url"):
                    blocks.append(self._video_block(vid["url"]))

        return blocks[:100]

    # ── Block builders ──

    @staticmethod
    def _paragraph_block(text):
        return {"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}]}}

    @staticmethod
    def _heading_block(text, level=2):
        h = f"heading_{level}"
        return {"object": "block", "type": h, h: {
            "rich_text": [{"type": "text", "text": {"content": text}}]}}

    @staticmethod
    def _callout_block(text, emoji="💡"):
        return {"object": "block", "type": "callout", "callout": {
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}],
            "icon": {"type": "emoji", "emoji": emoji}}}

    @staticmethod
    def _quote_block(text):
        return {"object": "block", "type": "quote", "quote": {
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}]}}

    @staticmethod
    def _image_block(url):
        return {"object": "block", "type": "image", "image": {
            "type": "external", "external": {"url": url}}}

    @staticmethod
    def _video_block(url):
        return {"object": "block", "type": "video", "video": {
            "type": "external", "external": {"url": url}}}

    @staticmethod
    def _divider_block():
        return {"object": "block", "type": "divider", "divider": {}}

    @staticmethod
    def _format_notion_date(date_str):
        try:
            return datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S").isoformat()
        except ValueError:
            return date_str

    @staticmethod
    def _chunk_text(text, max_len=2000):
        chunks = []
        while len(text) > max_len:
            sp = text.rfind("\n", 0, max_len)
            if sp == -1:
                sp = text.rfind("。", 0, max_len)
            if sp == -1:
                sp = max_len
            chunks.append(text[:sp])
            text = text[sp:].lstrip()
        if text:
            chunks.append(text)
        return chunks

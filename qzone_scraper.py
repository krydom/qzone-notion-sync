"""
QQ空间博文抓取器
支持抓取：说说（emotions）、日志（blogs）
支持内容：文字、图片URL、视频URL
支持时间范围过滤 + 自动翻页
"""
import json
import re
import time
import logging
from datetime import datetime
from typing import Optional

import httpx

import config
from cookie_manager import load_cookies, extract_gtk

logger = logging.getLogger(__name__)


class QZoneScraper:
    """QQ空间内容抓取器"""

    BASE_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    }

    def __init__(self):
        self.cookies = load_cookies()
        self.gtk = extract_gtk(self.cookies)
        self.uin = self.cookies.get("uin", "").replace("o", "")
        self.referer = f"https://user.qzone.qq.com/{self.uin}"
        self.client = httpx.Client(
            cookies=self.cookies,
            headers={**self.BASE_HEADERS, "Referer": self.referer},
            timeout=15,
        )

    def close(self):
        self.client.close()

    # ────────── 说说 (Emotions) ──────────

    def fetch_emotions(
        self,
        after_ts: int = 0,
        before_ts: int = 0,
    ) -> list[dict]:
        """
        拉取时间范围内的所有说说，自动翻页

        参数:
            after_ts:  只要该时间戳之后的（不含），0 表示不限
            before_ts: 只要该时间戳之前的（不含），0 表示不限
        返回:
            符合时间范围的说说列表
        """
        all_results = []
        pos = 0
        page = 0
        page_size = config.PAGE_SIZE
        reached_boundary = False

        while page < config.MAX_PAGES:
            page += 1
            items = self._fetch_emotions_page(count=page_size, pos=pos)

            if not items:
                # 没有更多数据了
                break

            for item in items:
                ts = item.get("timestamp", 0)

                # 接口按时间倒序返回（最新在前）
                # 如果当前条目已经比 after_ts 更老，后面都不用看了
                if after_ts and ts <= after_ts:
                    reached_boundary = True
                    break

                # 跳过比 before_ts 更新的
                if before_ts and ts >= before_ts:
                    continue

                all_results.append(item)

            if reached_boundary:
                break

            pos += page_size
            time.sleep(0.3)  # 翻页间隔

        logger.info(
            f"说说抓取完成: {len(all_results)} 条 "
            f"(翻了 {page} 页, after={self._ts_display(after_ts)}, "
            f"before={self._ts_display(before_ts)})"
        )
        return all_results

    def _fetch_emotions_page(self, count: int = 20, pos: int = 0) -> list[dict]:
        """拉取单页说说"""
        url = (
            "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/"
            "cgi-bin/emotion_cgi_msglist_v6"
        )
        params = {
            "uin": self.uin,
            "ftype": 0,
            "sort": 0,
            "pos": pos,
            "num": count,
            "replynum": 0,
            "g_tk": self.gtk,
            "format": "json",
        }

        try:
            resp = self.client.get(url, params=params)
            data = self._parse_response(resp.text)
        except Exception as e:
            logger.error(f"拉取说说失败 (pos={pos}): {e}")
            return []

        if not data or data.get("code") != 0:
            if pos == 0:
                logger.error(f"说说接口返回异常: {data}")
            return []

        results = []
        for msg in data.get("msglist", []) or []:
            # 只保留自己发表的，跳过好友动态
            msg_uin = str(msg.get("uin", ""))
            if msg_uin != self.uin:
                continue
            item = self._parse_emotion(msg)
            if item:
                results.append(item)

        return results

    def _parse_emotion(self, msg: dict) -> Optional[dict]:
        """解析单条说说"""
        try:
            tid = msg.get("tid", "")
            content = msg.get("content", "").strip()
            created_time = msg.get("created_time", 0)

            # 图片
            images = []
            for pic in msg.get("pic", []) or []:
                url = (
                    pic.get("url3")
                    or pic.get("url2")
                    or pic.get("url1")
                )
                if url:
                    images.append(url)

            # 视频 & 实况图
            videos = []
            for vid in msg.get("video", []) or []:
                video_url = vid.get("video_url", "") or vid.get("url3", "")
                thumb_url = vid.get("url1", "")

                # 实况图判断：时长极短(<=3秒)、或无视频URL只有缩略图、或URL含livephoto
                try:
                    duration = int(vid.get("video_time", 0) or vid.get("time", 0) or 0)
                except (ValueError, TypeError):
                    duration = 0

                is_live_photo = (
                    (duration <= config.LIVE_PHOTO_MAX_DURATION)
                    or (not video_url and thumb_url)
                    or ("livephoto" in video_url.lower() if video_url else False)
                )

                if is_live_photo and thumb_url:
                    # 实况图当作普通图片
                    images.append(thumb_url)
                    logger.debug(f"实况图转图片: {thumb_url[:60]}")
                elif video_url:
                    videos.append({
                        "url": video_url,
                        "thumb": thumb_url,
                    })

            # 转发内容
            forward = None
            rt_con = msg.get("rt_con", {})
            if rt_con and rt_con.get("content"):
                forward = {
                    "nick": msg.get("rt_uinname", "未知"),
                    "content": rt_con.get("content", "").strip(),
                }

            return {
                "id": tid,
                "type": "emotion",
                "content": content,
                "created_time": datetime.fromtimestamp(created_time).strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "timestamp": created_time,
                "images": images,
                "videos": videos,
                "forward": forward,
            }
        except Exception as e:
            logger.warning(f"解析说说失败: {e}")
            return None

    # ────────── 日志 (Blogs) ──────────

    def fetch_blogs(
        self,
        after_ts: int = 0,
        before_ts: int = 0,
    ) -> list[dict]:
        """
        拉取时间范围内的所有日志，自动翻页

        参数:
            after_ts:  只要该时间戳之后的（不含），0 表示不限
            before_ts: 只要该时间戳之前的（不含），0 表示不限
        返回:
            符合时间范围的日志列表（含完整正文）
        """
        # 先拉取元数据列表（带翻页 + 时间过滤）
        target_metas = []
        pos = 0
        page = 0
        page_size = config.PAGE_SIZE
        reached_boundary = False

        while page < config.MAX_PAGES:
            page += 1
            metas = self._fetch_blog_list_page(count=page_size, pos=pos)

            if not metas:
                break

            for meta in metas:
                ts = meta.get("timestamp", 0)

                if after_ts and ts <= after_ts:
                    reached_boundary = True
                    break

                if before_ts and ts >= before_ts:
                    continue

                target_metas.append(meta)

            if reached_boundary:
                break

            pos += page_size
            time.sleep(0.3)

        # 再逐篇拉取正文
        results = []
        for meta in target_metas:
            blog = self.fetch_blog_content(meta["blogId"])
            if blog:
                results.append(blog)
            time.sleep(0.5)

        logger.info(
            f"日志抓取完成: {len(results)} 篇 "
            f"(翻了 {page} 页, after={self._ts_display(after_ts)}, "
            f"before={self._ts_display(before_ts)})"
        )
        return results

    def _fetch_blog_list_page(self, count: int = 15, pos: int = 0) -> list[dict]:
        """拉取单页日志元数据"""
        url = (
            "https://user.qzone.qq.com/proxy/domain/b.qzone.qq.com/"
            "cgi-bin/blognew/get_abs"
        )
        params = {
            "hostUin": self.uin,
            "uin": self.uin,
            "blogType": 0,
            "cateName": "",
            "cateHex": "",
            "reqInfo": 7,
            "pos": pos,
            "num": count,
            "sortType": 0,
            "g_tk": self.gtk,
            "format": "json",
        }

        try:
            resp = self.client.get(url, params=params)
            data = self._parse_response(resp.text)
        except Exception as e:
            logger.error(f"拉取日志列表失败 (pos={pos}): {e}")
            return []

        if not data or data.get("code") != 0:
            return []

        blogs = []
        for item in data.get("data", {}).get("list", []) or []:
            blogs.append({
                "blogId": item.get("blogId", ""),
                "title": item.get("title", "无标题"),
                "timestamp": item.get("pubTime", 0),
            })

        return blogs

    def fetch_blog_content(self, blog_id: str) -> Optional[dict]:
        """拉取单篇日志的完整内容"""
        url = (
            "https://user.qzone.qq.com/proxy/domain/b.qzone.qq.com/"
            "cgi-bin/blognew/blog_output_data"
        )
        params = {
            "uin": self.uin,
            "blogid": blog_id,
            "g_tk": self.gtk,
            "format": "json",
        }

        try:
            resp = self.client.get(url, params=params)
            data = self._parse_response(resp.text)
        except Exception as e:
            logger.error(f"拉取日志内容失败 (id={blog_id}): {e}")
            return None

        if not data or data.get("code") != 0:
            return None

        blog_data = data.get("data", {})
        content_html = blog_data.get("content", "")
        text_content = self._html_to_text(content_html)
        image_urls = self._extract_images_from_html(content_html)

        return {
            "id": f"blog_{blog_id}",
            "type": "blog",
            "title": blog_data.get("title", "无标题"),
            "content": text_content,
            "content_html": content_html,
            "created_time": datetime.fromtimestamp(
                blog_data.get("pubTime", 0)
            ).strftime("%Y-%m-%d %H:%M:%S"),
            "timestamp": blog_data.get("pubTime", 0),
            "images": image_urls,
            "videos": [],
            "forward": None,
        }

    # ────────── 工具方法 ──────────

    def _parse_response(self, text: str) -> dict:
        """解析QQ空间接口返回（可能是JSONP格式）"""
        text = text.strip()
        match = re.search(r"^\w+\((.*)\);?$", text, re.DOTALL)
        if match:
            text = match.group(1)
        return json.loads(text)

    @staticmethod
    def _html_to_text(html: str) -> str:
        """简易HTML转纯文本"""
        text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
        text = re.sub(r"</?p[^>]*>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", "", text)
        text = text.replace("&nbsp;", " ")
        text = text.replace("&lt;", "<")
        text = text.replace("&gt;", ">")
        text = text.replace("&amp;", "&")
        text = text.replace("&quot;", '"')
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    @staticmethod
    def _extract_images_from_html(html: str) -> list[str]:
        """从HTML中提取图片URL"""
        return re.findall(r'<img[^>]+src="([^"]+)"', html, re.IGNORECASE)

    @staticmethod
    def _ts_display(ts: int) -> str:
        """时间戳转可读字符串，用于日志"""
        if not ts:
            return "无限制"
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

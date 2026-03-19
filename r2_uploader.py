"""
Cloudflare R2 媒体持久化模块
下载QQ空间的图片/视频，上传到 R2，返回永久URL
"""
import hashlib
import logging
import mimetypes
import os
import time
from io import BytesIO
from typing import Optional
from urllib.parse import urlparse

import boto3
import httpx
from botocore.config import Config as BotoConfig

import config

logger = logging.getLogger(__name__)


class R2Uploader:
    """Cloudflare R2 文件上传器"""

    def __init__(self):
        self.client = self._create_s3_client()
        self.bucket = config.R2_BUCKET_NAME
        self.public_url = config.R2_PUBLIC_URL.rstrip("/")
        self.http = httpx.Client(
            timeout=config.MEDIA_DOWNLOAD_TIMEOUT,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Referer": "https://user.qzone.qq.com/",
            },
        )
        # 统计
        self.uploaded_count = 0
        self.skipped_count = 0
        self.failed_count = 0

    def _create_s3_client(self):
        """创建兼容 S3 的 R2 客户端"""
        return boto3.client(
            "s3",
            endpoint_url=config.R2_ENDPOINT_URL,
            aws_access_key_id=config.R2_ACCESS_KEY_ID,
            aws_secret_access_key=config.R2_SECRET_ACCESS_KEY,
            config=BotoConfig(
                signature_version="s3v4",
                retries={"max_attempts": 3, "mode": "adaptive"},
            ),
            region_name="auto",
        )

    def close(self):
        self.http.close()

    # ────────── 核心方法 ──────────

    def persist_post_media(self, post: dict) -> dict:
        """
        处理一条博文中的所有媒体文件：
        1. 下载原始URL
        2. 上传到R2
        3. 替换post中的URL为R2永久链接

        直接修改并返回 post 字典
        """
        post_id = post["id"]
        timestamp = post.get("timestamp", 0)

        # 用日期做目录结构: qzone/2024/01/15/{post_id}/
        date_prefix = time.strftime("%Y/%m/%d", time.localtime(timestamp)) if timestamp else "unknown"
        base_key = f"qzone/{date_prefix}/{post_id}"

        # 处理图片
        if post.get("images"):
            new_images = []
            for i, img_url in enumerate(post["images"]):
                r2_url = self._download_and_upload(
                    source_url=img_url,
                    r2_key=f"{base_key}/img_{i:03d}",
                    media_type="image",
                )
                new_images.append(r2_url if r2_url else img_url)
            post["images"] = new_images

        # 处理视频：先下载检测时长，短视频(<=3s)转为图片
        if post.get("videos"):
            new_videos = []
            images_to_add = []
            for i, vid in enumerate(post["videos"]):
                video_url = vid.get("url", "")
                thumb_url = vid.get("thumb", "")

                if not video_url:
                    continue

                # 先下载视频到内存检测时长
                duration = self._get_video_duration(video_url)
                if duration is not None and duration <= 3:
                    # 短视频/实况图：用缩略图当图片
                    logger.info(
                        f"📸 短视频({duration:.1f}s)转为图片: {video_url[:60]}"
                    )
                    if thumb_url:
                        r2_thumb = self._download_and_upload(
                            source_url=thumb_url,
                            r2_key=f"{base_key}/livephoto_{i:03d}",
                            media_type="image",
                        )
                        images_to_add.append(r2_thumb if r2_thumb else thumb_url)
                    continue

                # 正常视频
                new_vid = dict(vid)

                # 视频缩略图
                if thumb_url:
                    r2_thumb = self._download_and_upload(
                        source_url=thumb_url,
                        r2_key=f"{base_key}/vid_{i:03d}_thumb",
                        media_type="image",
                    )
                    if r2_thumb:
                        new_vid["thumb"] = r2_thumb

                # 视频文件
                if config.R2_UPLOAD_VIDEOS:
                    r2_video = self._download_and_upload(
                        source_url=video_url,
                        r2_key=f"{base_key}/vid_{i:03d}",
                        media_type="video",
                    )
                    if r2_video:
                        new_vid["url"] = r2_video

                new_videos.append(new_vid)

            post["videos"] = new_videos
            # 短视频转的图片追加到图片列表
            if images_to_add:
                post["images"] = post.get("images", []) + images_to_add

        return post

    def _get_video_duration(self, video_url: str) -> Optional[float]:
        """
        下载视频并用 ffprobe 检测时长（秒）
        返回 None 表示检测失败
        """
        import subprocess
        import tempfile

        if not video_url or not video_url.startswith("http"):
            return None

        try:
            # 下载视频到临时文件
            resp = self.http.get(video_url)
            resp.raise_for_status()

            with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
                tmp.write(resp.content)
                tmp_path = tmp.name

            # 用 ffprobe 获取时长
            result = subprocess.run(
                [
                    "ffprobe", "-v", "quiet",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    tmp_path,
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )

            # 清理临时文件
            import os
            os.unlink(tmp_path)

            if result.returncode == 0 and result.stdout.strip():
                duration = float(result.stdout.strip())
                logger.debug(f"视频时长: {duration:.1f}s | {video_url[:60]}")
                return duration

        except Exception as e:
            logger.debug(f"视频时长检测失败: {e} | {video_url[:60]}")

        return None

    def _download_and_upload(
        self,
        source_url: str,
        r2_key: str,
        media_type: str = "image",
    ) -> Optional[str]:
        """
        下载文件并上传到R2
        返回R2公开URL，失败返回None
        """
        if not source_url or not source_url.startswith("http"):
            return None

        try:
            # 1. 检查R2上是否已存在（基于URL哈希的去重）
            url_hash = hashlib.md5(source_url.encode()).hexdigest()[:12]
            ext = self._guess_extension(source_url, media_type)
            full_key = f"{r2_key}_{url_hash}{ext}"

            if self._key_exists(full_key):
                self.skipped_count += 1
                logger.debug(f"R2已存在，跳过: {full_key}")
                return f"{self.public_url}/{full_key}"

            # 2. 下载原始文件
            resp = self.http.get(source_url)
            resp.raise_for_status()

            content = resp.content
            content_type = (
                resp.headers.get("content-type", "").split(";")[0].strip()
                or self._guess_content_type(ext)
            )

            if len(content) < 100:
                logger.warning(f"文件过小({len(content)}B)，可能已失效: {source_url[:80]}")
                self.failed_count += 1
                return None

            # 3. 上传到R2
            self.client.put_object(
                Bucket=self.bucket,
                Key=full_key,
                Body=content,
                ContentType=content_type,
                CacheControl="public, max-age=31536000, immutable",
                Metadata={
                    "source": "qzone",
                    "original-url": source_url[:512],
                },
            )

            self.uploaded_count += 1
            r2_url = f"{self.public_url}/{full_key}"
            logger.info(f"☁️  上传R2成功: {full_key} ({len(content) / 1024:.1f}KB)")
            return r2_url

        except httpx.HTTPStatusError as e:
            logger.warning(
                f"下载失败 HTTP {e.response.status_code}: {source_url[:80]}"
            )
            self.failed_count += 1
            return None
        except Exception as e:
            logger.warning(f"上传R2失败: {e} | URL: {source_url[:80]}")
            self.failed_count += 1
            return None

    def _key_exists(self, key: str) -> bool:
        """检查R2上是否已存在该key"""
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except self.client.exceptions.ClientError:
            return False
        except Exception:
            return False

    # ────────── 批量处理 ──────────

    def persist_all_posts(self, posts: list[dict]) -> list[dict]:
        """
        批量处理所有博文的媒体
        返回处理后的 posts 列表（URL已替换为R2链接）
        """
        total_media = sum(
            len(p.get("images", [])) + len(p.get("videos", []))
            for p in posts
        )
        logger.info(f"☁️  开始R2媒体持久化: {len(posts)} 条博文, 约 {total_media} 个媒体文件")

        self.uploaded_count = 0
        self.skipped_count = 0
        self.failed_count = 0

        for i, post in enumerate(posts):
            media_count = len(post.get("images", [])) + len(post.get("videos", []))
            if media_count == 0:
                continue

            self.persist_post_media(post)

            # 每处理5条打印进度
            if (i + 1) % 5 == 0:
                logger.info(
                    f"  进度: {i + 1}/{len(posts)} | "
                    f"上传:{self.uploaded_count} 跳过:{self.skipped_count} 失败:{self.failed_count}"
                )

            # 礼貌延迟，避免QQ空间图片服务器限速
            time.sleep(0.2)

        logger.info(
            f"☁️  R2持久化完成: 上传 {self.uploaded_count} | "
            f"跳过 {self.skipped_count} | 失败 {self.failed_count}"
        )
        return posts

    # ────────── 工具方法 ──────────

    @staticmethod
    def _guess_extension(url: str, media_type: str = "image") -> str:
        """从URL或类型推断文件扩展名"""
        parsed = urlparse(url)
        path = parsed.path.lower()

        # 从URL路径中提取
        for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
                     ".mp4", ".mov", ".avi", ".webm", ".m4v"):
            if ext in path:
                return ext

        # 回退到默认
        if media_type == "video":
            return ".mp4"
        return ".jpg"

    @staticmethod
    def _guess_content_type(ext: str) -> str:
        """根据扩展名猜测Content-Type"""
        mapping = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".avi": "video/x-msvideo",
            ".webm": "video/webm",
        }
        return mapping.get(ext.lower(), "application/octet-stream")

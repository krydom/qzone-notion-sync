#!/usr/bin/env python3
"""
QQ空间 → Notion 同步主脚本
由 cron 每12小时调用一次
"""
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import config
from cookie_manager import load_cookies, check_cookie_valid
from qzone_scraper import QZoneScraper
from notion_writer import NotionWriter
from r2_uploader import R2Uploader
from ai_enricher import enrich_posts_batch

# ───── 日志配置 ─────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(
            Path(config.LOG_DIR) / "sync.log", encoding="utf-8"
        ),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("sync")


def load_sync_state() -> dict:
    """
    加载同步状态，返回:
    {
        "ids": set(),              # 已同步的博文ID
        "last_sync_time": 0,       # 上次同步完成的时间戳
    }
    """
    if not Path(config.SYNCED_FILE).exists():
        return {"ids": set(), "last_sync_time": 0}
    with open(config.SYNCED_FILE, "r") as f:
        data = json.load(f)
    return {
        "ids": set(data.get("ids", [])),
        "last_sync_time": data.get("last_sync_time", 0),
    }


def save_sync_state(ids: set, last_sync_time: int = 0):
    """保存同步状态（已同步ID + 上次同步时间）"""
    with open(config.SYNCED_FILE, "w") as f:
        json.dump(
            {
                "ids": list(ids),
                "last_sync_time": last_sync_time,
                "updated_at": datetime.now().isoformat(),
            },
            f,
            ensure_ascii=False,
            indent=2,
        )


def parse_time_str(time_str: str) -> int:
    """
    将时间字符串转为 Unix 时间戳
    支持格式: "2024-01-01" 或 "2024-01-01 12:00:00"
    返回 0 表示无效/空
    """
    if not time_str or not time_str.strip():
        return 0
    time_str = time_str.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(time_str, fmt).timestamp())
        except ValueError:
            continue
    logger.warning(f"无法解析时间: '{time_str}'，忽略")
    return 0


def resolve_time_boundaries(last_sync_time: int) -> tuple[int, int]:
    """
    确定本次抓取的时间边界 (after_ts, before_ts)

    优先级:
    1. .env 中的 FETCH_AFTER / FETCH_BEFORE（手动指定，用于回填历史数据等）
    2. synced.json 中的 last_sync_time（自动增量同步）
    3. 均为0（首次运行，抓取全部）
    """
    # 手动指定优先
    after_ts = parse_time_str(config.FETCH_AFTER)
    before_ts = parse_time_str(config.FETCH_BEFORE)

    # 没有手动指定 after 时，使用上次同步时间
    if not after_ts and last_sync_time:
        after_ts = last_sync_time

    return after_ts, before_ts


def send_alert(message: str):
    """
    发送告警通知（Cookie失效等）
    可接入: 企业微信机器人 / Bark / Telegram Bot / 邮件
    """
    logger.critical(f"🚨 告警: {message}")

    # 创建标记文件
    alert_file = Path(config.DATA_DIR) / "ALERT_COOKIE_EXPIRED"
    alert_file.write_text(
        f"{datetime.now().isoformat()}\n{message}", encoding="utf-8"
    )

    # ──── 按需替换为实际通知方式 ────
    # 企业微信Webhook:
    # import httpx
    # httpx.post("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_KEY",
    #     json={"msgtype": "text", "text": {"content": message}})
    #
    # Bark (iOS):
    # import httpx
    # httpx.get(f"https://api.day.app/YOUR_KEY/{message}")
    #
    # QQ (通过你的OpenClaw QQ bot):
    # 可以调用OpenClaw的消息接口给自己发QQ消息


def main():
    start_time = time.time()
    logger.info("=" * 60)
    logger.info("🚀 开始QQ空间 → Notion 同步")
    logger.info("=" * 60)

    # 1. 检查Cookie有效性
    try:
        cookies = load_cookies()
    except FileNotFoundError:
        logger.error("未找到cookies，请先运行: python cookie_manager.py")
        sys.exit(1)

    if not check_cookie_valid(cookies):
        send_alert(
            "QQ空间Cookie已失效！请重新运行 cookie_manager.py 扫码登录。"
        )
        logger.error("Cookie已失效，终止同步")
        sys.exit(1)

    # 2. 初始化
    scraper = QZoneScraper()
    writer = NotionWriter()
    r2 = None
    if config.R2_ENABLED:
        try:
            r2 = R2Uploader()
            logger.info("☁️  R2媒体持久化已启用")
        except Exception as e:
            logger.warning(f"R2初始化失败，将使用原始URL: {e}")
    else:
        logger.info("☁️  R2媒体持久化已关闭，使用QQ空间原始URL")

    sync_state = load_sync_state()
    synced_ids = sync_state["ids"]
    last_sync_time = sync_state["last_sync_time"]
    sync_start_ts = int(time.time())  # 记录本次同步开始时间
    new_count = 0
    skip_count = 0
    new_posts = []

    # 3. 计算时间边界
    after_ts, before_ts = resolve_time_boundaries(last_sync_time)
    if after_ts:
        logger.info(
            f"⏰ 抓取范围: {datetime.fromtimestamp(after_ts).strftime('%Y-%m-%d %H:%M:%S')} 之后"
        )
    else:
        logger.info("⏰ 抓取范围: 全部（首次同步）")
    if before_ts:
        logger.info(
            f"⏰ 抓取范围: {datetime.fromtimestamp(before_ts).strftime('%Y-%m-%d %H:%M:%S')} 之前"
        )

    try:
        # 4. 抓取说说
        logger.info("📱 正在抓取说说...")
        emotions = scraper.fetch_emotions(after_ts=after_ts, before_ts=before_ts)

        # 5. 抓取日志
        logger.info("📝 正在抓取日志...")
        blogs = scraper.fetch_blogs(after_ts=after_ts, before_ts=before_ts)

        # 6. 合并并按时间排序（旧的先同步）
        all_posts = emotions + blogs
        all_posts.sort(key=lambda x: x.get("timestamp", 0))

        # 6.5 过滤已同步的（双重保险：时间边界 + ID去重）
        new_posts = [p for p in all_posts if p["id"] not in synced_ids]
        skip_count = len(all_posts) - len(new_posts)
        logger.info(
            f"共获取 {len(all_posts)} 条内容，"
            f"新增 {len(new_posts)} 条，跳过 {skip_count} 条已同步"
        )

        # 7. R2媒体持久化（批量处理，替换URL后再写入Notion）
        if r2 and new_posts:
            logger.info("☁️  开始下载媒体并上传到R2...")
            r2.persist_all_posts(new_posts)

        # 8. AI分析（标题生成 + 分类）
        if new_posts:
            ai_data = enrich_posts_batch(new_posts)
            if ai_data:
                writer.set_ai_data(ai_data)

        # 9. 逐条写入Notion
        for post in new_posts:
            post_id = post["id"]

            page_id = writer.write_post(post)
            if page_id:
                synced_ids.add(post_id)
                new_count += 1
                save_sync_state(synced_ids, last_sync_time)  # 保存进度但暂不更新时间

            time.sleep(0.5)  # Notion API 限速

    except Exception as e:
        logger.exception(f"同步过程发生异常: {e}")
    finally:
        scraper.close()
        if r2:
            r2.close()

    # 10. 更新同步时间并保存
    #     只在有新内容写入成功 或 本次没有新内容（说明已是最新）时更新时间
    if new_count > 0 or len(new_posts) == 0:
        save_sync_state(synced_ids, sync_start_ts)
        logger.info(
            f"⏰ 下次抓取将从 "
            f"{datetime.fromtimestamp(sync_start_ts).strftime('%Y-%m-%d %H:%M:%S')} 之后开始"
        )
    else:
        # 部分失败，不更新时间，下次重试
        save_sync_state(synced_ids, last_sync_time)
        logger.warning("⏰ 存在写入失败，保留上次同步时间，下次重试")

    # 11. 汇总
    elapsed = time.time() - start_time
    logger.info("=" * 60)
    logger.info(f"✅ 同步完成！耗时 {elapsed:.1f}s")
    logger.info(f"   新增: {new_count} 条 | 跳过(已同步): {skip_count} 条")
    logger.info(f"   累计已同步: {len(synced_ids)} 条")
    logger.info("=" * 60)


if __name__ == "__main__":
    main()

# QZone → Notion Sync

自动抓取 QQ空间说说和日志，通过 Cloudflare R2 永久保存媒体文件，使用 Claude Code CLI 智能生成标题、分类和标签，同步到 Notion Database。支持 NotionNext 等静态博客框架。

## 功能特性

- **增量同步** — 基于时间边界自动翻页，每次只抓取上次同步之后的新内容
- **媒体持久化** — 图片/视频上传到 Cloudflare R2，永久可访问（QQ空间外链会过期）
- **AI 智能分析** — 通过 Claude Code CLI 自动生成标题、分类和标签，支持图片内容识别
- **实况图检测** — 通过 ffprobe 分析视频时长，自动将短视频（实况图）转为图片
- **可定制分类/标签** — 通过 JSON 配置文件自定义分类规则和标签规则
- **NotionNext 兼容** — 属性结构适配 NotionNext 博客框架（type/status/slug/tags 等）
- **Cookie 失效告警** — 自动检测登录态，失效时告警并终止，不会写入错误数据
- **定时执行** — 通过 cron 每12小时自动运行

## 架构

```
Cron (每12小时)
  │
  ▼
sync.py ─── Cookie检查 → 时间边界计算 → QQ空间抓取(自动翻页)
  │                                         │
  │                              R2媒体持久化(图片/视频上传)
  │                                         │
  │                              AI分析(Claude Code CLI)
  │                              ├─ 标题生成(说说)
  │                              ├─ 分类(categories.json)
  │                              ├─ 标签(tags.json)
  │                              └─ 图片内容识别
  │                                         │
  │                              写入Notion Database
  │                                         │
  └──────────────── 更新同步时间 ◄───────────┘
```

## 项目结构

```
qzone-notion-sync/
├── sync.py                 # 主入口
├── config.py               # 配置加载
├── cookie_manager.py       # QQ空间 Cookie 管理
├── qzone_scraper.py        # QQ空间抓取（自动翻页 + 实况图检测）
├── r2_uploader.py          # Cloudflare R2 媒体持久化
├── ai_enricher.py          # Claude Code CLI AI 分析
├── notion_writer.py        # Notion API 写入
├── categories.json         # 📝 自定义分类规则
├── tags.json               # 📝 自定义标签规则
├── notion_properties.json  # 📝 Notion 属性名映射
├── requirements.txt        # Python 依赖
├── setup.sh                # 一键安装脚本
├── .env.example            # 环境变量模板
├── .gitignore
└── LICENSE
```

## 前置条件

- **Python 3.10+**
- **Claude Code CLI** — `npm install -g @anthropic-ai/claude-code`，需要 Claude Pro/Max 订阅
- **ffmpeg** — `sudo apt install ffmpeg`（用于视频时长检测）
- **Cloudflare 账号** — 创建 R2 存储桶
- **Notion 账号** — 创建 Integration 和 Database

## 快速开始

### 1. 安装

```bash
git clone https://github.com/yourname/qzone-notion-sync.git
cd qzone-notion-sync
bash setup.sh
```

### 2. 配置 Notion

1. 在 [notion.so/my-integrations](https://www.notion.so/my-integrations) 创建 Integration
2. 创建 Database，添加属性（参考 [Notion Database 设置](#notion-database-设置)）
3. 将 Integration 连接到 Database

### 3. 配置 Cloudflare R2

1. 在 Cloudflare Dashboard 创建 R2 Bucket
2. Manage R2 API Tokens → Create API Token → Object Read & Write
3. 配置公开访问（r2.dev 子域名或自定义域名）

### 4. 填写配置

```bash
nano .env
```

```env
QQ_NUMBER=你的QQ号
NOTION_TOKEN=ntn_xxxx
NOTION_DATABASE_ID=xxxx
R2_ACCOUNT_ID=xxxx
R2_ACCESS_KEY_ID=xxxx
R2_SECRET_ACCESS_KEY=xxxx
R2_PUBLIC_URL=https://pub-xxxx.r2.dev
```

### 5. 自定义分类和标签

编辑 `categories.json`（分类，AI会从中选一个）：

```json
{
  "categories": {
    "日常": "日常生活、心情、随想等",
    "旅行": "旅游、出行、外出活动",
    "美食": "吃喝、餐厅、烹饪",
    "技术": "编程、技术、软硬件",
    "游戏": "电子游戏、手游、桌游",
    "影音": "电影、音乐、演出、动画"
  },
  "default": "日常"
}
```

编辑 `tags.json`（标签，AI会选择所有符合的）：

```json
{
  "tags": {
    "电影": "内容涉及电影、观影",
    "音乐": "内容涉及音乐、演唱会、live演出",
    "游戏": "内容涉及电子游戏",
    "美食": "内容涉及美食、餐厅",
    "宠物": "内容涉及宠物、猫狗等动物"
  }
}
```

### 6. 获取 Cookie 并运行

```bash
source venv/bin/activate
python cookie_manager.py    # 扫码登录
python sync.py              # 手动测试
```

### 7. 设置定时任务

```bash
crontab -e
# 添加：每12小时执行
0 0,12 * * * cd /path/to/qzone-notion-sync && ./venv/bin/python sync.py >> logs/cron.log 2>&1
```

## Notion Database 设置

### 基础属性

| 属性名 | 类型 | 说明 |
|--------|------|------|
| title | Title | 博文标题（AI 生成或原标题）|
| date | Date | 原始发布时间 |
| category | Select | AI 分类 |
| tags | Multi-select | AI 标签 |
| slug | Rich Text | URL 友好的唯一标识 |

### NotionNext 用户额外属性

| 属性名 | 类型 | 说明 |
|--------|------|------|
| type | Select | 固定值 `Post` |
| status | Select | 固定值 `Published` |
| summary | Rich Text | 留空 |

属性名可以通过 `notion_properties.json` 自定义映射。

## 增量同步机制

1. **首次运行** — 抓取全部内容
2. **后续运行** — 只抓取 `last_sync_time` 之后的新内容
3. **同步成功** — 自动更新 `last_sync_time`
4. **部分失败** — 不更新时间，下次重试
5. **双重去重** — 时间边界 + 博文 ID

### 手动回填历史数据

```env
FETCH_AFTER=2023-01-01
FETCH_BEFORE=2024-01-01
```

跑完后清空这两行恢复自动增量。

## 日常维护

### Cookie 刷新

QQ空间 Cookie 通常 7-30 天失效。失效时脚本会自动停止并告警。

```bash
python cookie_manager.py    # 重新扫码
```

### 查看日志

```bash
tail -50 logs/sync.log
```

### 重置同步

```bash
rm data/synced.json         # 下次运行会重新全量同步
```

## 配置参考

| 环境变量 | 必填 | 说明 |
|---------|------|------|
| `QQ_NUMBER` | ✅ | QQ 号 |
| `NOTION_TOKEN` | ✅ | Notion Integration Token |
| `NOTION_DATABASE_ID` | ✅ | Notion Database ID |
| `R2_ACCOUNT_ID` | ✅ | Cloudflare Account ID |
| `R2_ACCESS_KEY_ID` | ✅ | R2 API Access Key |
| `R2_SECRET_ACCESS_KEY` | ✅ | R2 API Secret Key |
| `R2_PUBLIC_URL` | ✅ | R2 公开访问 URL |
| `R2_BUCKET_NAME` | | 默认 `qzone-media` |
| `R2_ENABLED` | | 默认 `true` |
| `R2_UPLOAD_VIDEOS` | | 默认 `true` |
| `CLAUDE_CLI_PATH` | | 留空自动查找 |
| `LIVE_PHOTO_MAX_DURATION` | | 实况图判定阈值（秒），默认 `3` |
| `FETCH_AFTER` | | 手动指定抓取起点 |
| `FETCH_BEFORE` | | 手动指定抓取终点 |

| 配置文件 | 说明 |
|---------|------|
| `categories.json` | 分类名称和描述，AI 据此选择 |
| `tags.json` | 标签名称和描述，AI 选择所有匹配项 |
| `notion_properties.json` | Notion Database 属性名映射 |

## 已知限制

- **QQ空间无官方 API** — 依赖内部接口 + Cookie，接口可能变动
- **Cookie 会过期** — 7-30 天有效期，需要手动扫码刷新
- **WSL2 弹窗** — 首次扫码需要浏览器窗口（WSLg 或 X Server）
- **AI 准确度** — 纯图片无文字的内容分类可能不够准确
- **Notion API 限速** — ~3 请求/秒，脚本已内置延迟

## License

MIT

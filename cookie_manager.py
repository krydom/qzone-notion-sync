"""
QQ空间Cookie管理器
通过 Playwright 打开QQ登录页面，用户扫码后保存cookies
"""
import json
import time
import logging
from pathlib import Path
from playwright.sync_api import sync_playwright
import config

logger = logging.getLogger(__name__)


def get_cookies_interactive():
    """交互式获取QQ空间cookies（需要扫码登录）"""
    print("=" * 50)
    print("  QQ空间登录 — 请在弹出的浏览器窗口中扫码登录")
    print("=" * 50)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()

        # 直接打开QQ空间登录页
        login_url = f"https://user.qzone.qq.com/{config.QQ_NUMBER}"
        page.goto(login_url, wait_until="domcontentloaded", timeout=60000)

        print("\n⏳ 等待登录完成...")
        print("   请在浏览器中完成扫码或账密登录")
        print("   （最长等待 3 分钟）\n")

        # 记录页面加载后的初始 cookie 状态
        # 页面加载时 QQ 会预设一些 cookie，不能仅凭 p_skey 存在就判断登录成功
        initial_cookies = context.cookies()
        initial_pskey = ""
        for c in initial_cookies:
            if c["name"] == "p_skey":
                initial_pskey = c["value"]
                break

        logged_in = False
        timeout = 180  # 3分钟
        start = time.time()

        while time.time() - start < timeout:
            cookies = context.cookies()

            # 找到当前的 p_skey
            current_pskey = ""
            for c in cookies:
                if c["name"] == "p_skey":
                    current_pskey = c["value"]
                    break

            # 登录成功的判定：p_skey 存在、非空、且与初始值不同
            if current_pskey and current_pskey != initial_pskey:
                print("🔑 检测到登录态，等待页面加载完成...")
                time.sleep(5)
                cookies = context.cookies()  # 重新获取完整cookies
                logged_in = True
                break

            time.sleep(1)

        if not logged_in:
            print("❌ 登录超时（3分钟），请重试")
            browser.close()
            return False

        browser.close()

    # 验证关键 cookie
    cookie_dict = {c["name"]: c["value"] for c in cookies}
    required = ["p_skey", "p_uin", "uin"]
    missing = [k for k in required if k not in cookie_dict]

    if missing:
        print(f"⚠️  警告: 缺少部分cookie: {missing}")
        print("   登录可能不完整，建议重试")

    # 保存
    cookie_data = {
        "cookies": cookies,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "qq_number": config.QQ_NUMBER,
    }

    with open(config.COOKIES_FILE, "w", encoding="utf-8") as f:
        json.dump(cookie_data, f, ensure_ascii=False, indent=2)

    cookie_count = len(cookies)
    has_pskey = "p_skey" in cookie_dict
    print(f"\n✅ Cookies已保存到 {config.COOKIES_FILE}")
    print(f"   共 {cookie_count} 个cookie，p_skey={'✅' if has_pskey else '❌'}")
    return True


def load_cookies() -> dict:
    """加载已保存的cookies，返回 {cookie_name: cookie_value} 字典"""
    if not Path(config.COOKIES_FILE).exists():
        raise FileNotFoundError(
            "未找到cookies文件，请先运行: python cookie_manager.py"
        )

    with open(config.COOKIES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    cookies = {}
    for c in data["cookies"]:
        cookies[c["name"]] = c["value"]

    required = ["p_skey", "p_uin", "uin"]
    missing = [k for k in required if k not in cookies]
    if missing:
        logger.warning(f"缺少关键cookies: {missing}，可能需要重新登录")

    return cookies


def load_raw_cookies() -> list[dict]:
    """加载原始cookies列表（用于Playwright注入）"""
    if not Path(config.COOKIES_FILE).exists():
        return []
    with open(config.COOKIES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("cookies", [])


def extract_gtk(cookies: dict) -> int:
    """从 p_skey 计算 g_tk 值（QQ空间接口签名参数）"""
    p_skey = cookies.get("p_skey", "")
    hash_val = 5381
    for ch in p_skey:
        hash_val += (hash_val << 5) + ord(ch)
    return hash_val & 0x7FFFFFFF


def check_cookie_valid(cookies: dict) -> bool:
    """快速检查cookies是否可能仍然有效"""
    import re
    import httpx

    gtk = extract_gtk(cookies)
    uin = cookies.get("uin", "").replace("o", "")

    url = (
        "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/"
        "cgi-bin/emotion_cgi_msglist_v6"
    )
    params = {
        "uin": uin,
        "ftype": 0,
        "sort": 0,
        "pos": 0,
        "num": 1,
        "replynum": 0,
        "g_tk": gtk,
        "format": "json",
    }

    try:
        resp = httpx.get(
            url,
            params=params,
            cookies=cookies,
            headers={"Referer": f"https://user.qzone.qq.com/{uin}"},
            timeout=15,
        )

        # QQ空间接口可能返回 JSONP 格式: _Callback({...});
        text = resp.text.strip()
        match = re.search(r"^\w+\((.*)\);?$", text, re.DOTALL)
        if match:
            text = match.group(1)

        data = json.loads(text)
        return data.get("code", -1) == 0
    except Exception as e:
        logger.error(f"Cookie有效性检查失败: {e}")
        return False


if __name__ == "__main__":
    get_cookies_interactive()

import json
import re
import time
from datetime import datetime
from pathlib import Path
import requests
from flask import Flask, jsonify, render_template

app = Flask(__name__)

WEIBO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://weibo.com/",
}

state = {
    "message": "未开始",
    "qrid": "",
    "qr_image_url": "",
    "cookie_text": "",
    "cookie_saved_path": "",
    "updated_at": "",
}

qr_session = requests.Session()
COOKIE_TXT_PATH = Path("weibo_cookie.txt")


def set_state(**kwargs):
    for key, value in kwargs.items():
        state[key] = value
    state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_jsonp(payload: str):
    match = re.search(r"\((\{.*\})\)", payload)
    if not match:
        raise ValueError(f"无法解析 JSONP: {payload[:120]}")
    return json.loads(match.group(1))


def cookiejar_to_header(cookie_jar):
    return "; ".join(f"{c.name}={c.value}" for c in cookie_jar)


def save_cookie_txt(cookie_text: str):
    COOKIE_TXT_PATH.write_text(cookie_text, encoding="utf-8")


def now_callback():
    return f"STK_{int(time.time() * 1000)}"


def persist_cookies(cookie_jar, source: str):
    cookie_text = cookiejar_to_header(cookie_jar)
    save_cookie_txt(cookie_text)
    set_state(
        message=f"{source}成功，已保存 Cookie 到 {COOKIE_TXT_PATH.resolve()}",
        cookie_text=cookie_text,
        cookie_saved_path=str(COOKIE_TXT_PATH.resolve()),
    )


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/qrcode/new")
def api_qrcode_new():
    cb = now_callback()
    resp = qr_session.get(
        "https://login.sina.com.cn/sso/qrcode/image",
        params={"entry": "weibo", "size": 180, "callback": cb},
        headers=WEIBO_HEADERS,
        timeout=15,
    )
    data = parse_jsonp(resp.text)
    if data.get("retcode") != 20000000:
        return jsonify({"ok": False, "message": f"二维码生成失败: {data.get('msg')}"}), 500

    payload = data.get("data", {})
    image_url = payload.get("image", "")
    if image_url.startswith("//"):
        image_url = f"https:{image_url}"

    set_state(
        message="二维码已生成，请用微博 App 扫码并确认。",
        qrid=payload.get("qrid", ""),
        qr_image_url=image_url,
        cookie_text="",
        cookie_saved_path="",
    )
    return jsonify({"ok": True, "qrid": state["qrid"], "qr_image_url": image_url})


@app.get("/api/qrcode/check")
def api_qrcode_check():
    # 已经完成登录并持久化 Cookie 时，后续轮询直接返回成功，避免前端竞态导致状态被覆盖。
    if state.get("cookie_text"):
        return jsonify({"ok": True, "status": "ok", "message": state.get("message", "登录已完成")})

    qrid = state.get("qrid")
    if not qrid:
        return jsonify({"ok": False, "message": "请先生成二维码。"}), 400

    cb = now_callback()
    resp = qr_session.get(
        "https://login.sina.com.cn/sso/qrcode/check",
        params={"entry": "weibo", "qrid": qrid, "callback": cb},
        headers=WEIBO_HEADERS,
        timeout=15,
    )
    data = parse_jsonp(resp.text)
    retcode = data.get("retcode")

    if retcode == 50114001:
        set_state(message="等待扫码...")
        return jsonify({"ok": True, "status": "waiting", "message": state["message"]})
    if retcode == 50114002:
        set_state(message="已扫码，请在手机上确认登录。")
        return jsonify({"ok": True, "status": "scanned", "message": state["message"]})
    if retcode == 50114003:
        set_state(message="二维码已过期，请重新生成。")
        return jsonify({"ok": True, "status": "expired", "message": state["message"]})
    # 微博会返回“该二维码已登录，请重新扫描”等提示，属于二维码已被使用，不是系统异常。
    if isinstance(data.get("msg"), str) and "该二维码已登录" in data.get("msg"):
        set_state(message="二维码已被使用，请重新扫码。")
        return jsonify({"ok": True, "status": "expired", "message": state["message"]})
    if retcode != 20000000:
        set_state(message=f"登录状态异常: {data.get('msg')}")
        return jsonify({"ok": False, "status": "error", "message": state["message"]}), 500

    alt = (data.get("data") or {}).get("alt")
    if not alt:
        set_state(message="扫码成功但未拿到凭证 alt。")
        return jsonify({"ok": False, "status": "error", "message": state["message"]}), 500

    login_resp = qr_session.get(
        "https://login.sina.com.cn/sso/login.php",
        params={
            "entry": "weibo",
            "returntype": "TEXT",
            "crossdomain": 1,
            "cdult": 3,
            "domain": "weibo.com",
            "alt": alt,
            "savestate": 30,
        },
        headers=WEIBO_HEADERS,
        timeout=15,
    )
    login_data = login_resp.json()
    if str(login_data.get("retcode")) != "0":
        set_state(message=f"登录换票失败: {login_data.get('reason', '未知错误')}")
        return jsonify({"ok": False, "status": "error", "message": state["message"]}), 500

    for url in login_data.get("crossDomainUrlList", []):
        try:
            qr_session.get(url, headers=WEIBO_HEADERS, timeout=10)
        except requests.RequestException:
            continue

    # 补一次 weibo 首页，确保目标域 Cookie 完整落地。
    try:
        qr_session.get("https://weibo.com/", headers=WEIBO_HEADERS, timeout=10)
    except requests.RequestException:
        pass

    if not qr_session.cookies:
        set_state(message="登录成功但未提取到 Cookie。")
        return jsonify({"ok": False, "status": "error", "message": state["message"]}), 500

    persist_cookies(qr_session.cookies, "扫码登录")
    return jsonify({"ok": True, "status": "ok", "message": state["message"]})


@app.get("/api/status")
def api_status():
    return jsonify(state)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)

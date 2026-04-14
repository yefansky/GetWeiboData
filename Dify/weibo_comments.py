import random
import re
import time

import requests


def main(url: str, cookie: str) -> dict:
    """抓取微博评论，返回多种格式。

    Returns:
        {
            "result": Markdown字符串（主输出，兼容旧版）,
            "markdown": Markdown字符串,
            "json": JSON字符串（含元信息+评论列表）,
            "text": 纯文本（每条评论一行）,
            "list": 字符串数组（每条评论一个元素）,
            "error": 错误信息（成功时为空字符串）,
        }
    """
    empty = {"result": "", "markdown": "", "json": {}, "text": "", "list": [], "count": 0, "error": ""}

    if not url:
        return {**empty, "error": "未传入 url 参数"}
    if not cookie:
        return {**empty, "error": "未传入 cookie 参数"}

    try:
        bid = _extract_bid(url)
        mid = _bid_to_mid(bid)
    except Exception as e:
        return {**empty, "error": f"URL解析失败: {e}"}

    session = _build_session(cookie)

    try:
        session.get("https://weibo.com/", headers={"Referer": "weibo.com/"}, timeout=10)
    except Exception:
        pass

    # 策略1：桌面端 API
    desk_main, desk_child = _fetch_desktop(session, mid)

    # 策略2：mobile API 补充
    all_main, all_child = desk_main, desk_child
    if len(desk_main) + len(desk_child) < 20:
        m2, c2 = _fetch_mobile(session, mid)
        all_main += m2
        all_child += c2

    comments = _dedup(all_main + all_child)
    if not comments:
        return {**empty, "error": "未抓取到任何评论，Cookie可能已过期"}

    meta = {
        "url": url,
        "mid": mid,
        "main_comment_count": len(all_main),
        "child_comment_count": len(all_child),
        "total_unique_count": len(comments),
        "scraped_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    output = {
        "meta": meta,
        "comments": comments,
    }

    md = _to_markdown(meta, comments)
    txt = _to_text(comments)
    lst = _to_list(comments)

    return {
        "result": md,
        "markdown": md,
        "json": output,
        "text": txt,
        "list": lst,
        "count": len(comments),
        "error": "",
    }


# ── 格式化 ──────────────────────────────────────────────────

def _to_markdown(meta, comments):
    lines = [
        "# 微博评论导出", "",
        f"- URL: {meta['url']}",
        f"- MID: {meta['mid']}",
        f"- 一级评论数: {meta['main_comment_count']}",
        f"- 二级评论数: {meta['child_comment_count']}",
        f"- 去重后总数: {meta['total_unique_count']}",
        f"- 抓取时间: {meta['scraped_at']}", "",
        "## 评论明细", "",
    ]
    if not comments:
        lines.append("_无可用评论数据_")
        return "\n".join(lines)
    for i, c in enumerate(comments, 1):
        lines.append(f"### {i}. {c.get('username') or '未知用户'}")
        lines.append(f"- 评论ID: `{c['comment_id']}`")
        if c.get("parent_comment_id"):
            lines.append(f"- 父评论ID: `{c['parent_comment_id']}`")
        lines.append(f"- 时间: {c.get('created_at') or ''}")
        lines.append(f"- 点赞: {c.get('like_count')}")
        text = (c.get("text") or "").replace("\n", "  \n")
        lines.append(f"- 内容: {text}")
        lines.append("")
    return "\n".join(lines)


def _to_text(comments):
    """纯文本，每条评论一行：[用户名] 评论内容"""
    lines = []
    for c in comments:
        name = c.get("username") or "未知用户"
        text = (c.get("text") or "").replace("\n", " ")
        prefix = "[回复] " if c.get("parent_comment_id") else ""
        lines.append(f"{prefix}{name}: {text}")
    return "\n".join(lines)


def _to_list(comments):
    """字符串数组，每条评论一个元素"""
    result = []
    for c in comments:
        name = c.get("username") or "未知用户"
        text = (c.get("text") or "").replace("\n", " ")
        prefix = "[回复] " if c.get("parent_comment_id") else ""
        result.append(f"{prefix}{name}: {text}")
    return result


# ── 抓取 ────────────────────────────────────────────────────

def _fetch_desktop(session, mid, pages=20):
    main, child, max_id = [], [], None
    csrf = _csrf(session)
    hdrs = {"Referer": "https://weibo.com/", "X-XSRF-TOKEN": csrf, "X-Requested-With": "XMLHttpRequest"}
    for _ in range(pages):
        p = {"is_reload": 1, "id": mid, "is_show_bulletin": 2, "is_mix": 0, "count": 20, "fetch_level": 0}
        if max_id is not None:
            p["max_id"] = max_id
        try:
            r = session.get("https://weibo.com/ajax/statuses/buildComments", params=p, headers=hdrs, timeout=15)
            if r.status_code != 200:
                break
            d = r.json()
        except Exception:
            break
        if d.get("ok") != 1:
            break
        items = d.get("data") or []
        if not items:
            break
        for it in items:
            main.append(_fmt(it))
            for ch in (it.get("comments") or []):
                if isinstance(ch, dict):
                    child.append(_fmt(ch, parent=str(it.get("id"))))
        max_id = d.get("max_id")
        if max_id is None or str(max_id) == "0":
            break
        time.sleep(random.uniform(2, 4.5))
    return main, child


def _fetch_mobile(session, mid, pages=20):
    main, child = [], []
    for page in range(1, pages + 1):
        try:
            d = _retry(session, "https://m.weibo.cn/api/comments/show", {"id": mid, "page": page})
        except Exception:
            break
        if d.get("ok") != 1:
            break
        items = (d.get("data") or {}).get("data") or []
        if not items:
            break
        for it in items:
            main.append(_fmt(it))
        time.sleep(random.uniform(1.5, 3.5))
    return main, child


# ── 工具函数 ────────────────────────────────────────────────

B62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _extract_bid(url):
    m = re.search(r"weibo\.com/\d+/([A-Za-z0-9]+)", url)
    if not m:
        raise ValueError(f"无法从 URL 提取 BID: {url}")
    return m.group(1)


def _bid_to_mid(bid):
    r = []
    for i in range(len(bid), 0, -4):
        s = max(i - 4, 0)
        n = str(sum(B62.index(c) * 62 ** (len(bid[s:i]) - j - 1) for j, c in enumerate(bid[s:i])))
        if s > 0:
            n = n.zfill(7)
        r.insert(0, n)
    return "".join(r)


def _build_session(cookie_text):
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://m.weibo.cn/",
        "X-Requested-With": "XMLHttpRequest",
    })
    for part in cookie_text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        n, v = part.split("=", 1)
        s.cookies.set(n.strip(), v.strip(), domain=".weibo.com")
        s.cookies.set(n.strip(), v.strip(), domain=".m.weibo.cn")
    return s


def _strip(text):
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    return re.sub(r"<[^>]+>", "", text).strip()


def _csrf(s):
    for n in ("XSRF-TOKEN", "SUBP", "WBPSESS"):
        v = s.cookies.get(n, domain=".weibo.com")
        if v:
            return v
    return ""


def _dedup(comments):
    seen, out = set(), []
    for c in comments:
        cid = c.get("comment_id")
        if cid and cid not in seen:
            seen.add(cid)
            out.append(c)
    return out


def _retry(session, url, params, retries=3):
    for attempt in range(retries):
        try:
            r = session.get(url, params=params, timeout=15)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            d = r.json()
            if d.get("ok") == -100:
                raise RuntimeError("风控")
            return d
        except Exception:
            time.sleep(min(2 ** attempt, 8) + random.uniform(0.3, 1))
    raise RuntimeError(f"请求失败: {url}")


def _fmt(item, parent=None):
    u = item.get("user") or {}
    return {
        "comment_id": str(item.get("id")),
        "parent_comment_id": parent,
        "created_at": item.get("created_at"),
        "like_count": item.get("like_counts") or item.get("like_count"),
        "username": u.get("screen_name"),
        "text": _strip(item.get("text", "")),
    }

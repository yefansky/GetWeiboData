import argparse
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests


BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _safe_print(*args, **kwargs):
    """兼容 Windows GBK 终端的打印，遇到无法编码的字符用 ? 替代。"""
    try:
        print(*args, **kwargs)
    except UnicodeEncodeError:
        text = " ".join(str(a) for a in args)
        sys.stdout.buffer.write(text.encode("utf-8", errors="replace") + b"\n")
        sys.stdout.flush()


def read_cookie(cookie_file: Path) -> str:
    if not cookie_file.exists():
        raise FileNotFoundError(f"Cookie 文件不存在: {cookie_file}")
    cookie_text = cookie_file.read_text(encoding="utf-8").strip()
    if not cookie_text:
        raise ValueError(f"Cookie 文件为空: {cookie_file}")
    return cookie_text


def base62_to_int(value: str) -> int:
    num = 0
    for char in value:
        num = num * 62 + BASE62_ALPHABET.index(char)
    return num


def bid_to_mid(bid: str) -> str:
    result = []
    for i in range(len(bid), 0, -4):
        start = max(i - 4, 0)
        chunk = bid[start:i]
        chunk_num = str(base62_to_int(chunk))
        if start > 0:
            chunk_num = chunk_num.zfill(7)
        result.insert(0, chunk_num)
    return "".join(result)


def extract_bid_from_url(weibo_url: str) -> str:
    match = re.search(r"weibo\.com/\d+/([A-Za-z0-9]+)", weibo_url)
    if not match:
        raise ValueError(f"无法从 URL 提取 BID: {weibo_url}")
    return match.group(1)


def build_session(cookie_text: str) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Referer": "https://m.weibo.cn/",
            "X-Requested-With": "XMLHttpRequest",
        }
    )
    for part in cookie_text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        session.cookies.set(name.strip(), value.strip(), domain=".weibo.com")
        session.cookies.set(name.strip(), value.strip(), domain=".m.weibo.cn")
    return session


def check_cookie_available(session: requests.Session) -> Dict:
    resp = session.get("https://weibo.com/ajax/profile/me", timeout=15)
    if resp.status_code != 200:
        return {"ok": 0, "http_status": resp.status_code, "message": "profile/me 非 200"}
    try:
        data = resp.json()
    except Exception:
        return {"ok": 0, "http_status": 200, "message": "profile/me 非 JSON"}
    return data


def strip_html_tags(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def request_json_with_retry(
    session: requests.Session,
    url: str,
    params: Dict,
    max_retries: int = 3,
    timeout: int = 15,
) -> Dict:
    last_error = None
    for attempt in range(max_retries):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}")
            data = resp.json()
            if data.get("ok") == -100:
                raise RuntimeError(f"风控/登录挑战: {data}")
            return data
        except Exception as exc:
            last_error = exc
            backoff = min(2 ** attempt, 8) + random.uniform(0.3, 1.2)
            time.sleep(backoff)
    raise RuntimeError(f"请求失败: {url}, params={params}, err={last_error}")


def parse_comment_item(item: Dict, parent_id: Optional[str] = None) -> Dict:
    user = item.get("user") or {}
    return {
        "comment_id": str(item.get("id")),
        "parent_comment_id": parent_id,
        "created_at": item.get("created_at"),
        "like_count": item.get("like_counts") or item.get("like_count"),
        "username": user.get("screen_name"),
        "user_id": user.get("id"),
        "text": strip_html_tags(item.get("text", "")),
    }


def is_max_id_end(max_id) -> bool:
    """判断 max_id 是否表示"已无更多数据"。"""
    if max_id is None:
        return True
    return str(max_id) == "0"


def get_csrf_token(session: requests.Session) -> str:
    """从 session cookie 中提取 XSRF-TOKEN / SUBP / WBPSESS 等作为 csrf。"""
    for name in ("XSRF-TOKEN", "SUBP", "WBPSESS"):
        val = session.cookies.get(name, domain=".weibo.com")
        if val:
            return val
    return ""


def fetch_comments_via_desktop(
    session: requests.Session,
    mid: str,
    max_pages: int,
) -> Tuple[List[Dict], List[Dict]]:
    """使用 weibo.com/ajax/statuses/buildComments 桌面端接口采集评论。"""
    main_comments: List[Dict] = []
    child_comments: List[Dict] = []
    max_id = None

    csrf = get_csrf_token(session)
    desktop_headers = {
        "Referer": "https://weibo.com/",
        "X-Requested-With": "XMLHttpRequest",
        "X-XSRF-TOKEN": csrf,
    }

    for page in range(1, max_pages + 1):
        params = {
            "is_reload": 1,
            "id": mid,
            "is_show_bulletin": 2,
            "is_mix": 0,
            "count": 20,
            "fetch_level": 0,
            "locale": "zh-CN",
        }
        if max_id is not None:
            params["max_id"] = max_id

        try:
            resp = session.get(
                "https://weibo.com/ajax/statuses/buildComments",
                params=params,
                headers=desktop_headers,
                timeout=15,
            )
            if resp.status_code != 200:
                print(f"[desktop] 第 {page} 页 HTTP {resp.status_code}，停止")
                break
            payload = resp.json()
        except Exception as exc:
            print(f"[desktop] 第 {page} 页请求失败，提前结束: {exc}")
            break

        if payload.get("ok") != 1:
            print(f"[desktop] 第 {page} 页返回 ok={payload.get('ok')}，停止")
            break

        # 桌面端 data 直接是列表，不是嵌套的 {data: [...], max_id: ...}
        items = payload.get("data") or []
        if not items:
            print(f"[desktop] 第 {page} 页无评论，停止")
            break

        for item in items:
            user = item.get("user") or {}
            parsed = {
                "comment_id": str(item.get("id")),
                "parent_comment_id": None,
                "created_at": item.get("created_at"),
                "like_count": item.get("like_counts") or item.get("like_count"),
                "username": user.get("screen_name"),
                "user_id": user.get("id"),
                "text": strip_html_tags(item.get("text", "")),
            }
            main_comments.append(parsed)

            # 桌面端 buildComments 已在 comments 字段中携带子评论，直接提取
            nested = item.get("comments")
            if isinstance(nested, list):
                for child in nested:
                    if isinstance(child, dict):
                        child_user = child.get("user") or {}
                        child_parsed = {
                            "comment_id": str(child.get("id")),
                            "parent_comment_id": str(item.get("id")),
                            "created_at": child.get("created_at"),
                            "like_count": child.get("like_counts") or child.get("like_count"),
                            "username": child_user.get("screen_name"),
                            "user_id": child_user.get("id"),
                            "text": strip_html_tags(child.get("text", "")),
                        }
                        child_comments.append(child_parsed)

        max_id = payload.get("max_id")
        print(f"[desktop] 第 {page} 页完成，一级 {len(main_comments)}，二级 {len(child_comments)}，next max_id={max_id}")

        if is_max_id_end(max_id):
            break
        time.sleep(random.uniform(2.0, 4.5))

    return main_comments, child_comments


def fetch_child_comments(session: requests.Session, root_comment_id: str, max_child_pages: int = 20) -> List[Dict]:
    result: List[Dict] = []
    max_id = None
    for _ in range(max_child_pages):
        params = {
            "cid": root_comment_id,
            "max_id_type": 0,
        }
        if max_id is not None:
            params["max_id"] = max_id
        payload = request_json_with_retry(session, "https://m.weibo.cn/comments/hotFlowChild", params)
        data = payload.get("data")
        # hotFlowChild 可能直接返回 list，也可能返回 {data: [...], max_id: ...}
        if isinstance(data, list):
            items = data
        else:
            data = data or {}
            items = data.get("data") or []
        if not items:
            break

        for item in items:
            result.append(parse_comment_item(item, parent_id=root_comment_id))
        max_id = payload.get("max_id") if isinstance(data, list) else data.get("max_id")
        if is_max_id_end(max_id):
            break
        time.sleep(random.uniform(0.8, 1.8))
    return result


def fetch_comments_via_show(
    session: requests.Session,
    mid: str,
    max_pages: int,
) -> Tuple[List[Dict], List[Dict]]:
    """使用 m.weibo.cn/api/comments/show 接口按 page 翻页采集评论。

    该接口每页约 10 条，用整数 page 参数翻页，比 hotflow + max_id 游标更可靠。
    """
    main_comments: List[Dict] = []
    child_comments: List[Dict] = []
    total_pages = max_pages

    for page in range(1, max_pages + 1):
        params = {"id": mid, "page": page}

        try:
            payload = request_json_with_retry(
                session, "https://m.weibo.cn/api/comments/show", params
            )
        except Exception as exc:
            print(f"[show] 第 {page} 页请求失败，提前结束: {exc}")
            break

        if payload.get("ok") != 1:
            print(f"[show] 第 {page} 页返回 ok={payload.get('ok')}，停止")
            break

        data = payload.get("data") or {}
        items = data.get("data") or []
        if not items:
            print(f"[show] 第 {page} 页无评论，停止")
            break

        # 首页时记录总页数
        if page == 1:
            api_max = data.get("max")
            if api_max and isinstance(api_max, int):
                total_pages = min(api_max, max_pages)
                print(f"[show] 接口报告共 {api_max} 页，将采集 {total_pages} 页")

        for item in items:
            parsed = parse_comment_item(item)
            main_comments.append(parsed)
            root_comment_id = str(item.get("id"))
            total_number = int(item.get("total_number") or 0)
            if total_number > 0:
                try:
                    children = fetch_child_comments(session, root_comment_id=root_comment_id)
                except Exception as exc:
                    print(f"[show] 抓取二级评论失败，comment_id={root_comment_id}: {exc}")
                    children = []
                if children:
                    child_comments.extend(children)

        print(f"[show] 第 {page}/{total_pages} 页完成，一级 {len(main_comments)}，二级 {len(child_comments)}")

        if page >= total_pages:
            break
        time.sleep(random.uniform(1.5, 3.5))

    return main_comments, child_comments


def fetch_comments(session: requests.Session, mid: str, max_pages: int) -> Tuple[List[Dict], List[Dict]]:
    """使用 m.weibo.cn/comments/hotflow 接口按 max_id 游标采集评论。"""
    main_comments: List[Dict] = []
    child_comments: List[Dict] = []
    max_id = None

    for page in range(1, max_pages + 1):
        params = {"id": mid, "mid": mid, "max_id_type": 0}
        if max_id is not None:
            params["max_id"] = max_id

        try:
            payload = request_json_with_retry(session, "https://m.weibo.cn/comments/hotflow", params)
        except Exception as exc:
            print(f"[hotflow] 第 {page} 页请求失败，提前结束: {exc}")
            break

        if payload.get("ok") != 1:
            print(f"[hotflow] 第 {page} 页返回 ok={payload.get('ok')}，停止")
            break

        data = payload.get("data") or {}
        items = data.get("data") or []
        if not items:
            print(f"[hotflow] 第 {page} 页无评论，停止")
            break

        for item in items:
            parsed = parse_comment_item(item)
            main_comments.append(parsed)
            root_comment_id = str(item.get("id"))
            total_number = int(item.get("total_number") or 0)
            if total_number > 0:
                try:
                    children = fetch_child_comments(session, root_comment_id=root_comment_id)
                except Exception as exc:
                    print(f"[hotflow] 抓取二级评论失败，comment_id={root_comment_id}: {exc}")
                    children = []
                if children:
                    child_comments.extend(children)

        max_id = data.get("max_id")
        print(f"[hotflow] 第 {page} 页完成，一级 {len(main_comments)}，二级 {len(child_comments)}，next max_id={max_id}")

        if is_max_id_end(max_id):
            print("[hotflow] max_id 为 0，已无更多评论")
            break
        time.sleep(random.uniform(1.2, 3.2))

    return main_comments, child_comments


def deduplicate_comments(comments: List[Dict]) -> List[Dict]:
    seen = set()
    result = []
    for item in comments:
        cid = item.get("comment_id")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        result.append(item)
    return result


def comments_to_markdown(meta: Dict, comments: List[Dict]) -> str:
    lines = [
        "# 微博评论导出",
        "",
        f"- URL: {meta.get('url', '')}",
        f"- MID: {meta.get('mid', '')}",
        f"- 一级评论数: {meta.get('main_comment_count', 0)}",
        f"- 二级评论数: {meta.get('child_comment_count', 0)}",
        f"- 去重后总数: {meta.get('total_unique_count', 0)}",
        f"- 抓取时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 评论明细",
        "",
    ]

    if not comments:
        lines.append("_无可用评论数据_")
        return "\n".join(lines)

    for idx, item in enumerate(comments, start=1):
        lines.append(f"### {idx}. {item.get('username') or '未知用户'}")
        lines.append(f"- 评论ID: `{item.get('comment_id')}`")
        parent_id = item.get("parent_comment_id")
        if parent_id:
            lines.append(f"- 父评论ID: `{parent_id}`")
        lines.append(f"- 时间: {item.get('created_at') or ''}")
        lines.append(f"- 点赞: {item.get('like_count')}")
        text = (item.get("text") or "").replace("\n", "  \n")
        lines.append(f"- 内容: {text}")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="使用本地微博 Cookie 抓取微博评论")
    parser.add_argument(
        "--url",
        default="https://weibo.com/7572025559/QzQQxqYrh?pagetype=profilefeed",
        help="微博详情页 URL",
    )
    parser.add_argument(
        "--cookie-file",
        default="weibo_cookie.txt",
        help="Cookie 文件路径（默认: weibo_cookie.txt）",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=10,
        help="最多抓取页数（默认: 10）",
    )
    parser.add_argument(
        "--output",
        default="weibo_comments.json",
        help="输出文件路径（默认: weibo_comments.json）",
    )
    parser.add_argument(
        "--output-md",
        default="weibo_comments.md",
        help="Markdown 输出路径（默认: weibo_comments.md）",
    )
    args = parser.parse_args()

    cookie_text = read_cookie(Path(args.cookie_file))
    bid = extract_bid_from_url(args.url)
    mid = bid_to_mid(bid)
    session = build_session(cookie_text)

    me = check_cookie_available(session)
    if me.get("ok") == 1:
        username = ((me.get("data") or {}).get("screen_name")) or "未知用户"
        print(f"Cookie 校验通过，当前登录用户: {username}")
    else:
        print(f"Cookie 校验接口未通过（继续尝试抓评论）: {me}")

    # 先访问 weibo.com 加载完整 cookie（XSRF-TOKEN、WBPSESS 等）
    print("正在访问 weibo.com 加载完整 cookie...")
    try:
        session.get("https://weibo.com/", headers={"Referer": "https://weibo.com/"}, timeout=10)
    except Exception:
        pass

    print(f"BID: {bid} -> MID: {mid}")

    # 优先使用桌面端接口（weibo.com/ajax/statuses/buildComments）
    print("=== 策略1: weibo.com/ajax/statuses/buildComments (桌面端) ===")
    desk_main, desk_child = fetch_comments_via_desktop(session, mid=mid, max_pages=args.max_pages)
    desk_total = len(desk_main) + len(desk_child)

    # 如果桌面端结果偏少，尝试 comments/show 补充
    show_main: List[Dict] = []
    show_child: List[Dict] = []
    if desk_total < 20:
        print(f"\n=== 策略2: m.weibo.cn/api/comments/show (page 翻页) 补充 ===")
        show_main, show_child = fetch_comments_via_show(session, mid=mid, max_pages=args.max_pages)

    # 如果仍不够，尝试 hotflow 补充
    hot_main: List[Dict] = []
    hot_child: List[Dict] = []
    combined = desk_total + len(show_main) + len(show_child)
    if combined < 20:
        print(f"\n=== 策略3: m.weibo.cn/comments/hotflow (max_id 游标) 补充 ===")
        hot_main, hot_child = fetch_comments(session, mid=mid, max_pages=args.max_pages)

    main_comments = desk_main + show_main + hot_main
    child_comments = desk_child + show_child + hot_child
    all_comments = deduplicate_comments(main_comments + child_comments)

    # 控制台打印所有评论
    _safe_print(f"\n{'='*60}")
    _safe_print(f"抓取结果: 一级 {len(main_comments)} 条, 二级 {len(child_comments)} 条, 去重后 {len(all_comments)} 条")
    _safe_print(f"{'='*60}")
    for idx, item in enumerate(all_comments, start=1):
        username = item.get("username") or "未知用户"
        parent = item.get("parent_comment_id")
        prefix = "  └─ 回复" if parent else ""
        _safe_print(f"[{idx}] {prefix}{username} | {item.get('created_at', '')} | 赞{item.get('like_count', 0)}")
        _safe_print(f"    {item.get('text', '')}")
        _safe_print()

    output_data = {
        "url": args.url,
        "mid": mid,
        "main_comment_count": len(main_comments),
        "child_comment_count": len(child_comments),
        "total_unique_count": len(all_comments),
        "comments": all_comments,
        "stable_status": {
            "note": "当遇到平台登录挑战/风控时，脚本会提前结束并保留已抓取结果。",
            "has_more_possible": True,
        },
    }
    Path(args.output).write_text(
        json.dumps(output_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    md_text = comments_to_markdown(output_data, all_comments)
    Path(args.output_md).write_text(md_text, encoding="utf-8")
    _safe_print(
        f"{'='*60}\n"
        f"抓取完成，"
        f"一级 {len(main_comments)} 条，二级 {len(child_comments)} 条，去重后 {len(all_comments)} 条，"
        f"已写入: {args.output} / {args.output_md}"
    )


if __name__ == "__main__":
    main()

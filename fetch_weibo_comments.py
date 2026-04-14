import argparse
import json
import random
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests


BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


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
                "Chrome/124.0.0.0 Safari/537.36"
            ),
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
        "like_count": item.get("like_counts"),
        "username": user.get("screen_name"),
        "user_id": user.get("id"),
        "text": strip_html_tags(item.get("text", "")),
    }


def fetch_child_comments(session: requests.Session, root_comment_id: str, max_child_pages: int = 20) -> List[Dict]:
    result: List[Dict] = []
    max_id: Optional[int] = None
    for _ in range(max_child_pages):
        params = {
            "cid": root_comment_id,
            "max_id_type": 0,
        }
        if max_id:
            params["max_id"] = max_id
        payload = request_json_with_retry(session, "https://m.weibo.cn/comments/hotFlowChild", params)
        data = payload.get("data") or {}
        items = data.get("data") or []
        if not items:
            break

        for item in items:
            result.append(parse_comment_item(item, parent_id=root_comment_id))
        max_id = data.get("max_id")
        if not max_id:
            break
        time.sleep(random.uniform(0.8, 1.8))
    return result


def fetch_comments(session: requests.Session, mid: str, max_pages: int) -> Tuple[List[Dict], List[Dict]]:
    main_comments: List[Dict] = []
    child_comments: List[Dict] = []
    max_id: Optional[int] = None

    for page in range(1, max_pages + 1):
        params = {"id": mid, "mid": mid, "max_id_type": 0}
        if max_id:
            params["max_id"] = max_id

        try:
            payload = request_json_with_retry(session, "https://m.weibo.cn/comments/hotflow", params)
        except Exception as exc:
            print(f"第 {page} 页请求失败，提前结束: {exc}")
            break
        data = payload.get("data") or {}
        items = data.get("data") or []
        if not items:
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
                    print(f"抓取二级评论失败，comment_id={root_comment_id}: {exc}")
                    children = []
                if children:
                    child_comments.extend(children)

        max_id = data.get("max_id")
        print(f"第 {page} 页抓取完成，一级评论 {len(main_comments)}，二级评论 {len(child_comments)}")
        if not max_id:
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
        default=3,
        help="最多抓取页数（默认: 3）",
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
    print(f"BID: {bid} -> MID: {mid}")

    main_comments, child_comments = fetch_comments(session, mid=mid, max_pages=args.max_pages)
    all_comments = deduplicate_comments(main_comments + child_comments)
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
    print(
        "抓取完成，"
        f"一级 {len(main_comments)} 条，二级 {len(child_comments)} 条，去重后 {len(all_comments)} 条，"
        f"已写入: {args.output} / {args.output_md}"
    )


if __name__ == "__main__":
    main()

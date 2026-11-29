"""
开放数据接口（只读）

供上游系统读取本工具已采集的数据。本模块只做「读出并返回」：
不触发下载、不做解析，也不改动现有界面与已有接口。

数据源与现有界面保持一致：
  - 公众号账号：accounts.json（与「公众号管理」页面读同一个文件）
  - 公众号文章：实时调用工具现有的文章列表抓取函数（与「文章列表」页面、按时间范围下载
    使用同一个函数），返回该公众号的文章列表，与是否已下载无关；不触发下载

公众号标识（fakeid）是 Base64，可能含 = + / 等字符，所以一律用查询参数传递，不放进路径。
"""

from datetime import date, datetime, time

from flask import Blueprint, jsonify, request

from backend.config import ACCOUNTS_FILE, load_json

open_bp = Blueprint("open", __name__, url_prefix="/open/v1")

ACCOUNT_FIELDS = (
    "fakeid", "bookId", "nickname", "alias",
    "round_head_img", "signature", "service_type", "added_time",
)
ARTICLE_FIELDS = (
    "title", "account", "author", "link", "cover_url", "digest",
    "publish_time", "is_original", "item_show_type", "review_id",
)
# 不限制数量：返回多少篇只由发布日期范围决定。分页大小是微信读书列表接口的单页上限
# （与工具「按时间范围下载」翻页大小一致），只是每次取多少条，不是数量上限
PAGE_SIZE = 20


# ── 公众号账号 ────────────────────────────────────────────

def read_accounts() -> list:
    """只读方式读取已收藏的公众号列表。"""
    accounts = load_json(ACCOUNTS_FILE, [])
    return accounts if isinstance(accounts, list) else []


def shape_accounts(raw_accounts: list) -> list:
    """整理对外返回的账号记录：只保留约定字段，去掉无标识的记录，按 fakeid 去重。"""
    shaped = []
    seen = set()
    for raw in raw_accounts:
        if not isinstance(raw, dict):
            continue
        fakeid = str(raw.get("fakeid") or "").strip()
        if not fakeid or fakeid in seen:
            continue
        seen.add(fakeid)
        item = {}
        for field in ACCOUNT_FIELDS:
            value = raw.get(field)
            if isinstance(value, str):
                value = value.strip()
            item[field] = value
        item["fakeid"] = fakeid
        shaped.append(item)
    return shaped


@open_bp.route("/accounts", methods=["GET"])
def list_accounts():
    """已收藏的公众号列表"""
    accounts = shape_accounts(read_accounts())
    return jsonify({"accounts": accounts, "total": len(accounts)})


# ── 公众号文章 ────────────────────────────────────────────

def fetch_article_page(fakeid: str, offset: int, limit: int, account_name: str) -> tuple:
    """调用工具现有的文章列表抓取函数，返回 (本页原始文章, 估算总数, 是否还有下一页)。

    延迟导入：抓取模块会加载整套抓取依赖，只在真正请求时才导入。
    """
    from backend.articles import _fetch_articles_page

    return _fetch_articles_page(fakeid, offset, limit, "", account_name=account_name)


def read_rate_limit() -> tuple:
    """返回 (当前是否处于微信读书频控冷却中, 剩余秒数)。"""
    from backend.weread_signer import get_rate_limit_status

    return get_rate_limit_status()


def waterwall_active() -> bool:
    """腾讯防水墙（人机验证）是否处于触发状态。"""
    from backend.waterwall import is_waterwall_active

    return bool(is_waterwall_active())


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _epoch(value) -> float:
    """秒级时间戳转数字；无效或不存在的记为 0。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 else 0.0


def _to_date(value):
    """YYYY-MM-DD 转日期；为空表示不限制该端。格式错误时抛 ValueError。"""
    if value is None or not value.strip():
        return None
    return date.fromisoformat(value.strip())


def _to_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def day_bounds(date_from=None, date_to=None) -> tuple:
    """发布日期范围换算成秒级时间戳：起始日 00:00:00 到截止日 23:59:59（含当天）。"""
    start_ts = datetime.combine(date_from, time.min).timestamp() if date_from else 0.0
    end_ts = datetime.combine(date_to, time.max).timestamp() if date_to else 0.0
    return start_ts, end_ts


def shape_listed_article(raw: dict, account_name: str) -> dict:
    """把抓取函数返回的一条文章整理成对外约定的字段。"""
    author = _text(raw.get("author"))
    return {
        "title": _text(raw.get("title")),
        "account": account_name,
        "author": author or account_name,
        "link": _text(raw.get("link")),
        "cover_url": _text(raw.get("cover")),
        "digest": _text(raw.get("digest")),
        "publish_time": _epoch(raw.get("update_time")),
        "is_original": bool(raw.get("is_original")),
        "item_show_type": raw.get("item_show_type", 0),
        "review_id": _text(raw.get("id")),
    }


def select_page_articles(page: list, account_name: str, start_ts: float = 0.0, end_ts: float = 0.0) -> tuple:
    """从抓取函数返回的一页文章里筛出发布日期范围内的文章。

    与工具「按时间范围下载」的判断口径一致：
      - 指定了日期范围时，发布时间未知的文章不返回；
      - 返回 (articles, all_before_start)。列表按发布时间倒序，当本页所有已知发布时间的文章
        都早于起始日期时 all_before_start 为 True，调用方不必再往后翻。
    """
    articles = []
    seen = set()
    timed = 0
    before_start = 0
    for raw in page:
        if not isinstance(raw, dict):
            continue
        published = _epoch(raw.get("update_time"))
        if published > 0:
            timed += 1
        link = _text(raw.get("link"))
        title = _text(raw.get("title"))
        if not link or not title or link in seen:
            continue
        if start_ts or end_ts:
            if published <= 0:
                continue
            if end_ts and published > end_ts:
                continue
            if start_ts and published < start_ts:
                before_start += 1
                continue
        seen.add(link)
        articles.append(shape_listed_article(raw, account_name))
    all_before_start = bool(start_ts) and timed > 0 and before_start >= timed
    return articles, all_before_start


@open_bp.route("/articles", methods=["GET"])
def list_articles():
    """指定公众号的文章列表（实时抓取，与是否已下载无关，不触发下载）

    数量不设上限，返回多少篇只由发布日期范围决定；按 offset 逐页往后取，直到 has_more 为 false。
    查询参数：
      fakeid          必填，公众号标识
      published_from  可选，发布日期起始（YYYY-MM-DD，含当天）
      published_to    可选，发布日期截止（YYYY-MM-DD，含当天）
      offset          可选，翻页起点，按上一页返回的 page_size 往后推
    返回：account、offset、page_size、has_more、articles
    """
    fakeid = (request.args.get("fakeid") or "").strip()
    if not fakeid:
        return jsonify({"error": "缺少 fakeid"}), 400
    try:
        date_from = _to_date(request.args.get("published_from"))
        date_to = _to_date(request.args.get("published_to"))
    except ValueError:
        return jsonify({"error": "日期格式应为 YYYY-MM-DD"}), 400
    if date_from is not None and date_to is not None and date_to < date_from:
        return jsonify({"error": "发布日期截止不能早于起始"}), 400

    account = next((item for item in shape_accounts(read_accounts()) if item["fakeid"] == fakeid), None)
    if account is None:
        return jsonify({"error": "公众号不在收藏列表中"}), 404

    offset = max(0, _to_int(request.args.get("offset"), 0))
    nickname = _text(account.get("nickname"))

    try:
        page, _estimated_total, can_continue = fetch_article_page(fakeid, offset, PAGE_SIZE, nickname)
    except PermissionError as e:
        return jsonify({"error": str(e) or "微信读书登录已失效，请在工具『账号池』页面重新登录"}), 401
    except Exception as e:  # 抓取函数抛出的都是可读的中文原因（账号池未登录、标识无效等）
        return jsonify({"error": f"获取文章列表失败：{e}"}), 502

    page = page if isinstance(page, list) else []
    start_ts, end_ts = day_bounds(date_from, date_to)
    articles, all_before_start = select_page_articles(page, nickname, start_ts, end_ts)

    # 抓取函数遇到限流不会报错而是返回空列表，这里识别出来并明确告知，避免被当成「没有文章」
    throttled, cooldown_left = read_rate_limit()
    need_verify = waterwall_active()
    if not page and (throttled or need_verify):
        if throttled:
            message = f"媒体工具触发微信读书频控，请 {int(cooldown_left or 0)} 秒后重试"
        else:
            message = "媒体工具触发微信人机验证，请先在工具界面完成滑块验证"
        return jsonify({"error": message, "need_verify": need_verify}), 503

    has_more = bool(page) and bool(can_continue) and not all_before_start
    return jsonify({
        "account": account,
        "offset": offset,
        "page_size": PAGE_SIZE,
        "has_more": has_more,
        "articles": articles,
    })

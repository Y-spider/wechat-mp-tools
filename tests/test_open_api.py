import sys
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    import flask  # noqa: F401

    from backend import open_api
    from backend.open_api import (
        ACCOUNT_FIELDS, ARTICLE_FIELDS, day_bounds, select_page_articles, shape_accounts,
        shape_listed_article,
    )

    HAS_FLASK = True
except ImportError:
    HAS_FLASK = False


@unittest.skipUnless(HAS_FLASK, "需要安装 flask")
class OpenApiDouyinTests(unittest.TestCase):
    def test_preserves_photo_order_and_pairs_each_live_video(self):
        cover = "https://example.com/photo.jpg"
        result = open_api.shape_douyin_aweme_images({
            "imagePostInfo": {"images": [
                {"urlList": [cover], "video": {"playAddr": [{"src": "https://example.com/one.mp4"}]}},
                {"url_list": [cover]},
                {"video": {"play_addr": {"uri": "video-id", "url_list": ["https://example.com/three.mp4"]}}},
                {},
            ]},
        }, "https://v.douyin.com/sample/")

        self.assertEqual(result["images"], [cover])
        self.assertEqual(result["media"], [
            {"position": 1, "image_url": cover, "video_url": "https://example.com/one.mp4"},
            {"position": 2, "image_url": cover, "video_url": None},
            {"position": 3, "image_url": None, "video_url": "https://example.com/three.mp4"},
            {"position": 4, "image_url": None, "video_url": None},
        ])

    def test_selects_static_image_with_the_same_priority_as_the_douyin_downloader(self):
        original = "https://example.com/original.jpg"
        download = "https://example.com/download.jpg"
        display = "https://example.com/display.jpg"
        watermark = "https://example.com/watermark.jpg"
        detail = {"images": [
            {"urlList": ["https://example.com/smaller.jpg", original, ""], "downloadUrlList": [download]},
            {"url_list": [""], "downloadUrlList": [download]},
            {"displayImage": {"urlList": [display]}, "ownerWatermarkImage": {"urlList": [watermark]}},
            {"owner_watermark_image": {"url_list": [watermark]}},
        ]}

        result = open_api.shape_douyin_aweme_images(detail, "https://v.douyin.com/sample/")

        self.assertEqual(result["images"], [original, download, display, watermark])

    def test_uses_full_description_and_ignores_unresolved_references(self):
        result = open_api.shape_douyin_aweme_images({
            "itemTitle": "漫画大透视…", "desc": "漫画大透视提示词分享 🐱\n后续正文",
        }, "https://v.douyin.com/sample/")
        self.assertEqual(result["title"], "漫画大透视提示词分享 🐱")
        self.assertEqual(result["description"], "漫画大透视提示词分享 🐱\n后续正文")
        result = open_api.shape_douyin_aweme_images({
            "desc": "$a", "previewTitle": "备用标题",
        }, "https://v.douyin.com/sample/")
        self.assertEqual(result["title"], "备用标题")

    def test_prefers_douyin_topics_over_plain_text_hashtags(self):
        detail = {"desc": "内容 #仅正文出现", "textExtra": [
            {"type": 0, "hashtagName": ""}, {"hashtagName": "漫画"}, {"hashtag_name": "漫画"},
        ], "chaList": [{"chaName": "提示词"}]}
        result = open_api.shape_douyin_aweme_images(detail, "https://v.douyin.com/sample/")
        self.assertEqual(result["topics"], ["漫画", "提示词"])
        result = open_api.shape_douyin_aweme_images({"desc": "内容 #漫画 ＃提示词 #漫画"}, "x")
        self.assertEqual(result["topics"], ["漫画", "提示词"])

    def test_regular_video_keeps_cover_without_video_in_media(self):
        cover = "https://example.com/cover.jpg"
        result = open_api.shape_douyin_aweme_images({
            "video": {"cover": {"url_list": [cover]}, "playAddr": ["https://example.com/video.mp4"]},
        }, "https://v.douyin.com/sample/")

        self.assertEqual(result["type"], "video")
        self.assertEqual(result["cover_url"], cover)
        self.assertEqual(result["media"], [])

@unittest.skipUnless(HAS_FLASK, "需要安装 flask")
class OpenApiAccountsTests(unittest.TestCase):
    def test_keeps_only_agreed_fields_and_strips_strings(self):
        accounts = shape_accounts([{
            "fakeid": " MzA3ODk3NzE4OQ== ",
            "bookId": "MP_WXS_3078977189",
            "nickname": " 表情研究所 ",
            "alias": "MzA3ODk3NzE4OQ==",
            "round_head_img": "https://example.com/a.png",
            "signature": "简介",
            "service_type": 1,
            "added_time": 1700000000.0,
            "internal_flag": "不应外泄",
        }])

        self.assertEqual(len(accounts), 1)
        self.assertEqual(sorted(accounts[0]), sorted(ACCOUNT_FIELDS))
        self.assertEqual(accounts[0]["fakeid"], "MzA3ODk3NzE4OQ==")
        self.assertEqual(accounts[0]["nickname"], "表情研究所")

    def test_drops_records_without_id_and_dedupes_by_fakeid(self):
        accounts = shape_accounts([
            {"nickname": "没有标识"},
            "not a dict",
            {"fakeid": "A==", "nickname": "第一个"},
            {"fakeid": "A==", "nickname": "重复"},
            {"fakeid": "B==", "nickname": "第二个"},
        ])

        self.assertEqual([a["fakeid"] for a in accounts], ["A==", "B=="])
        self.assertEqual(accounts[0]["nickname"], "第一个")

    def test_handles_missing_fields_and_non_string_values(self):
        accounts = shape_accounts([{"fakeid": "A=="}])

        self.assertEqual(accounts[0]["nickname"], None)
        self.assertEqual(accounts[0]["service_type"], None)


@unittest.skipUnless(HAS_FLASK, "需要安装 flask")
class OpenApiArticlesTests(unittest.TestCase):
    """文章列表接口返回的是实时抓取结果，这里用替身抓取函数，不访问微信。"""

    NICKNAME = "表情研究所"
    FAKEID = "MzA3ODk3NzE4OQ=="
    DAY = date(2023, 11, 15)

    def item(self, suffix, published=None, **overrides):
        item = {
            "title": f"文章 {suffix}", "link": f"https://mp.weixin.qq.com/s/{suffix}",
            "cover": "c.png", "digest": "摘要", "author": "作者",
            "update_time": datetime.combine(self.DAY, datetime.min.time()).timestamp() + 3600,
            "is_original": True, "item_show_type": 0, "id": "rid",
        }
        if published is not None:
            item["update_time"] = published
        item.update(overrides)
        return item

    def call(self, page, can_continue=0, fetch_error=None, throttled=False, verify=False, args=None):
        class FakeRequest:
            pass

        request = FakeRequest()
        request.args = {"fakeid": self.FAKEID, **(args or {})}
        accounts = [{"fakeid": self.FAKEID, "nickname": self.NICKNAME}]

        def fake_fetch(fakeid, offset, limit, account_name):
            self.fetch_calls.append((fakeid, offset, limit, account_name))
            if fetch_error:
                raise fetch_error
            return page, 0, can_continue

        self.fetch_calls = []
        with mock.patch.object(open_api, "request", request), \
                mock.patch.object(open_api, "ACCOUNTS_FILE", self._accounts_file(accounts)), \
                mock.patch.object(open_api, "fetch_article_page", fake_fetch), \
                mock.patch.object(open_api, "read_rate_limit", lambda: (throttled, 30)), \
                mock.patch.object(open_api, "waterwall_active", lambda: verify):
            response = open_api.list_articles()
        # 视图在成功时不带状态码（默认 200），出错时返回 (正文, 状态码)
        return response if isinstance(response, tuple) else (response, 200)

    def _accounts_file(self, accounts):
        import json
        import tempfile

        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(accounts, handle, ensure_ascii=False)
        handle.close()
        self.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
        return Path(handle.name)

    def test_returns_listed_articles_with_agreed_fields(self):
        page = [self.item("a"), self.item("b", author="")]

        body, status = self.call(page, can_continue=1)

        self.assertEqual(status, 200)
        self.assertTrue(body["has_more"])
        self.assertEqual([a["link"] for a in body["articles"]], [
            "https://mp.weixin.qq.com/s/a", "https://mp.weixin.qq.com/s/b",
        ])
        self.assertEqual(sorted(body["articles"][0]), sorted(ARTICLE_FIELDS))
        self.assertNotIn("path", body["articles"][0])
        self.assertEqual(body["articles"][0]["publish_time"], self.item("a")["update_time"])
        self.assertIs(body["articles"][0]["is_original"], True)
        # 没有作者时用公众号名称
        self.assertEqual(body["articles"][1]["author"], self.NICKNAME)

    def test_pages_with_the_fixed_page_size_and_ignores_limit(self):
        body, status = self.call([self.item("a")], args={"offset": 40, "limit": 5})

        self.assertEqual(status, 200)
        self.assertEqual(self.fetch_calls, [(self.FAKEID, 40, open_api.PAGE_SIZE, self.NICKNAME)])
        self.assertEqual((body["offset"], body["page_size"]), (40, open_api.PAGE_SIZE))
        self.assertNotIn("limit", body)
        self.assertFalse(body["has_more"])

    def test_filters_by_publish_date_and_skips_unknown_dates(self):
        old = datetime.combine(self.DAY - timedelta(days=40), datetime.min.time()).timestamp()
        new = datetime.combine(self.DAY + timedelta(days=40), datetime.min.time()).timestamp()
        page = [
            self.item("in"), self.item("old", old), self.item("new", new),
            self.item("unknown", 0), self.item("nolink", link=""), self.item("notitle", title=""),
            "not a dict",
        ]

        articles, all_before_start = select_page_articles(
            page, self.NICKNAME, *day_bounds(date(2023, 11, 1), date(2023, 11, 30)),
        )

        self.assertEqual([a["link"] for a in articles], ["https://mp.weixin.qq.com/s/in"])
        self.assertFalse(all_before_start)

    def test_keeps_everything_without_a_date_range(self):
        articles, all_before_start = select_page_articles(
            [self.item("unknown", 0), self.item("a")], self.NICKNAME,
        )

        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0]["publish_time"], 0.0)
        self.assertFalse(all_before_start)

    def test_reports_when_the_whole_page_is_older_than_the_start_date(self):
        old = datetime.combine(self.DAY - timedelta(days=40), datetime.min.time()).timestamp()
        older = datetime.combine(self.DAY - timedelta(days=80), datetime.min.time()).timestamp()

        articles, all_before_start = select_page_articles(
            [self.item("old", old), self.item("older", older)], self.NICKNAME, *day_bounds(self.DAY),
        )

        self.assertEqual((articles, all_before_start), ([], True))

    def test_stops_paging_when_the_page_is_older_than_the_start_date(self):
        old = datetime.combine(self.DAY - timedelta(days=40), datetime.min.time()).timestamp()
        start = (self.DAY - timedelta(days=1)).isoformat()

        body, status = self.call([self.item("old", old)], can_continue=1, args={
            "published_from": start, "published_to": start,
        })

        self.assertEqual(status, 200)
        self.assertFalse(body["has_more"])

    def test_day_bounds_cover_both_whole_days(self):
        start_ts, end_ts = day_bounds(date(2023, 11, 1), date(2023, 11, 30))

        self.assertEqual(datetime.fromtimestamp(start_ts), datetime(2023, 11, 1, 0, 0, 0))
        self.assertGreater(datetime.fromtimestamp(end_ts), datetime(2023, 11, 30, 23, 59, 59))
        self.assertEqual(day_bounds(None, None), (0.0, 0.0))

    def test_reports_throttling_instead_of_returning_an_empty_list(self):
        body, status = self.call([], throttled=True)

        self.assertEqual(status, 503)
        self.assertIn("频控", body["error"])
        self.assertIn("30", body["error"])

    def test_reports_human_verification(self):
        body, status = self.call([], verify=True)

        self.assertEqual(status, 503)
        self.assertTrue(body["need_verify"])

    def test_an_empty_page_is_a_normal_empty_result_when_not_throttled(self):
        body, status = self.call([], can_continue=1)

        self.assertEqual(status, 200)
        self.assertEqual((body["articles"], body["has_more"]), ([], False))

    def test_missing_login_is_reported_as_an_error(self):
        body, status = self.call([], fetch_error=RuntimeError("账号池中无可用微信读书账号"))

        self.assertEqual(status, 502)
        self.assertIn("账号池中无可用微信读书账号", body["error"])

    def test_expired_login_is_reported_as_unauthorized(self):
        body, status = self.call([], fetch_error=PermissionError())

        self.assertEqual(status, 401)
        self.assertIn("重新登录", body["error"])

    def test_rejects_bad_requests(self):
        for label, args, expected in [
            ("no fakeid", {"fakeid": ""}, 400),
            ("unknown account", {"fakeid": "ZZZ"}, 404),
            ("bad date", {"published_from": "2023/01/01"}, 400),
            ("reversed range", {"published_from": "2023-11-02", "published_to": "2023-11-01"}, 400),
        ]:
            with self.subTest(label):
                body, status = self.call([self.item("a")], args=args)
                self.assertEqual(status, expected)
                self.assertTrue(body["error"])
        self.assertEqual(self.fetch_calls, [])

    def test_shape_strips_strings_and_defaults(self):
        shaped = shape_listed_article({
            "title": " 标题 ", "link": " https://mp.weixin.qq.com/s/a ",
            "update_time": "1700000000", "is_original": "0", "id": " rid ",
        }, self.NICKNAME)

        self.assertEqual((shaped["title"], shaped["link"]), ("标题", "https://mp.weixin.qq.com/s/a"))
        self.assertEqual((shaped["publish_time"], shaped["is_original"]), (1700000000.0, True))
        self.assertEqual((shaped["author"], shaped["account"]), (self.NICKNAME, self.NICKNAME))
        self.assertEqual(shaped["review_id"], "rid")


@unittest.skipUnless(HAS_FLASK, "需要安装 flask")
class OpenApiXhsImagesTests(unittest.TestCase):
    class FakeLoginRequired(Exception):
        pass

    def setUp(self):
        self.app = flask.Flask(__name__)
        self.app.register_blueprint(open_api.open_bp)
        self.client = self.app.test_client()

    def fake_xhs_module(self, client):
        module = types.ModuleType("backend.xiaohongshu")
        module.XhsClient = lambda: client
        module.XhsLoginRequired = self.FakeLoginRequired
        return module

    def test_returns_note_metadata_and_unique_image_urls(self):
        parser = mock.Mock()
        parser.extract_links.return_value = ["https://www.xiaohongshu.com/explore/note123"]
        parser.get_note_detail.return_value = {
            "note_id": "note123",
            "note_url": "https://www.xiaohongshu.com/explore/note123",
            "title": "测试笔记",
            "desc": "图片说明",
            "type": "图文",
            "author": {"user_id": "u1", "nickname": "作者", "avatar": "a.jpg"},
            "cover": "cover.jpg",
            "images": [" image-1.jpg ", "image-2.jpg", "image-1.jpg", "", None],
        }

        with mock.patch.dict(sys.modules, {"backend.xiaohongshu": self.fake_xhs_module(parser)}):
            response = self.client.post("/open/v1/xhs/note/images", json={
                "url": "分享文本 https://www.xiaohongshu.com/explore/note123",
            })

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["success"])
        self.assertEqual(body["note_id"], "note123")
        self.assertEqual(body["image_count"], 2)
        self.assertEqual(body["images"], ["image-1.jpg", "image-2.jpg"])
        self.assertEqual(body["author"]["nickname"], "作者")
        parser.get_note_detail.assert_called_once_with(
            "https://www.xiaohongshu.com/explore/note123",
        )

    def test_rejects_missing_or_invalid_link(self):
        parser = mock.Mock()
        parser.extract_links.return_value = []

        with mock.patch.dict(sys.modules, {"backend.xiaohongshu": self.fake_xhs_module(parser)}):
            missing = self.client.post("/open/v1/xhs/note/images", json={})
            invalid = self.client.post("/open/v1/xhs/note/images", json={"url": "没有链接"})

        self.assertEqual(missing.status_code, 400)
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(invalid.get_json()["success"])

    def test_reports_xhs_login_requirement(self):
        parser = mock.Mock()
        parser.extract_links.return_value = ["https://www.xiaohongshu.com/explore/note123"]
        parser.get_note_detail.side_effect = self.FakeLoginRequired("需要登录小红书")

        with mock.patch.dict(sys.modules, {"backend.xiaohongshu": self.fake_xhs_module(parser)}):
            response = self.client.post("/open/v1/xhs/note/images", json={
                "url": "https://www.xiaohongshu.com/explore/note123",
            })

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["code"], "login_required")


if __name__ == "__main__":
    unittest.main()

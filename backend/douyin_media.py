"""共享抖音图文静态资源的选址规则。"""

_IMAGE_URL_KEYS = ("url_list", "urlList", "download_url_list", "downloadUrlList")
_FALLBACK_IMAGE_KEYS = ("display_image", "displayImage", "owner_watermark_image", "ownerWatermarkImage")


def select_image_url(image: dict) -> str:
    """优先取原图，只有原图与展示图都缺失时才取水印图。"""
    if not isinstance(image, dict):
        return ""
    candidates = [image, *(image.get(key) for key in _FALLBACK_IMAGE_KEYS)]
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        for key in _IMAGE_URL_KEYS:
            urls = candidate.get(key)
            if isinstance(urls, list):
                for item in reversed(urls):
                    if isinstance(item, str) and item.strip().startswith(("https://", "http://")):
                        return item.strip()
    return ""

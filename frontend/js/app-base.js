/**
 * 子路径部署支持。
 *
 * 脚本使用相对地址加载，因此可从自身 URL 推导应用前缀：
 * - http://127.0.0.1:5200/                    -> 空前缀
 * - https://www.qbstore.cn/wechat-mp-tools/   -> /wechat-mp-tools
 */
(function initAppBase() {
    const scriptUrl = new URL(document.currentScript.src, window.location.href);
    const suffix = '/js/app-base.js';
    const pathname = scriptUrl.pathname;
    const basePath = pathname.endsWith(suffix)
        ? pathname.slice(0, -suffix.length)
        : '';

    window.APP_BASE_PATH = basePath === '/' ? '' : basePath.replace(/\/$/, '');
    window.appUrl = function appUrl(path) {
        if (!path || typeof path !== 'string') return path;
        if (/^(?:[a-z]+:)?\/\//i.test(path) || path.startsWith('data:') || path.startsWith('blob:')) {
            return path;
        }
        const normalized = path.startsWith('/') ? path : `/${path}`;
        if (window.APP_BASE_PATH && (
            normalized === window.APP_BASE_PATH || normalized.startsWith(`${window.APP_BASE_PATH}/`)
        )) {
            return normalized;
        }
        return `${window.APP_BASE_PATH}${normalized}`;
    };

    // 兼容现有组件中直接调用 fetch('/api/...') 的写法。
    const nativeFetch = window.fetch.bind(window);
    window.fetch = function prefixedFetch(input, init) {
        if (typeof input === 'string') {
            return nativeFetch(window.appUrl(input), init);
        }
        if (input instanceof Request) {
            const url = new URL(input.url, window.location.href);
            if (url.origin === window.location.origin && url.pathname.startsWith('/')) {
                url.pathname = window.appUrl(url.pathname);
                input = new Request(url.toString(), input);
            }
        }
        return nativeFetch(input, init);
    };

    // 兼容上传组件中直接使用 XMLHttpRequest.open('/api/...') 的写法。
    const nativeOpen = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function prefixedOpen(method, url, ...rest) {
        return nativeOpen.call(this, method, window.appUrl(url), ...rest);
    };
})();

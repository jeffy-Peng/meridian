from __future__ import annotations

import base64
import io
import json
import re
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "public" / "company-logos"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140 Safari/537.36"
)

COMPANY_PAGES = {
    "apple": "https://www.apple.com/",
    "meta": "https://about.meta.com/",
    "google": "https://about.google/",
    "microsoft": "https://www.microsoft.com/",
    "amazon": "https://www.aboutamazon.com/",
    "bytedance": "https://www.bytedance.com/",
    "alibaba": "https://www.alibabagroup.com/",
    "tencent": "https://www.tencent.com/",
    "meituan": "https://about.meituan.com/",
    "pdd": "https://www.pddholdings.com/",
    "baidu": "https://home.baidu.com/",
    "jd": "https://www.jd.com/",
    "kuaishou": "https://www.kuaishou.com/",
    "xiaomi": "https://www.mi.com/global/",
    "trip": "https://group.trip.com/",
    "xiaohongshu": "https://www.xiaohongshu.com/",
    "didi": "https://www.didiglobal.com/",
    "nvidia": "https://www.nvidia.com/",
    "tesla": "https://www.tesla.com/",
    "samsung": "https://www.samsung.com/",
    "huawei": "https://www.huawei.com/",
    "oppo": "https://www.oppo.com/",
    "vivo": "https://www.vivo.com/",
    "openai": "https://openai.com/brand/",
    "anthropic": "https://www.anthropic.com/",
    "xai": "https://x.ai/",
    "deepseek": "https://www.deepseek.com/",
    "moonshot": "https://www.kimi.com/",
    "zhipu": "https://www.zhipuai.cn/",
    "minimax": "https://www.minimaxi.com/",
    "netease": "https://www.youdao.com/",
    "stepfun": "https://www.stepfun.com/",
}

# Some official pages block generic HTML clients or expose oversized icons. Their
# favicons are pinned to the official CDN or Google's cache of the official domain,
# then copied into this repository so the product never depends on those services.
PINNED_ASSETS = {
    "meta": "https://static.xx.fbcdn.net/rsrc.php/yf/r/-7pQO6hUGK_.svg",
    "alibaba": (
        "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.alibabagroup.com&size=128"
    ),
    "pdd": (
        "https://t1.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.pinduoduo.com&size=128"
    ),
    "kuaishou": (
        "https://t2.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.kuaishou.com&size=128"
    ),
    "trip": (
        "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://group.trip.com&size=128"
    ),
    "jd": (
        "https://t1.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.jd.com&size=128"
    ),
    "openai": (
        "https://cdn.openai.com/brand/openai-logos.zip"
    ),
    "tesla": (
        "https://t3.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.tesla.com&size=128"
    ),
    "moonshot": (
        "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.kimi.com&size=128"
    ),
    "zhipu": (
        "https://t0.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&"
        "fallback_opts=TYPE,SIZE,URL&url=http://www.zhipuai.cn&size=128"
    ),
    "netease": "https://ydlunacommon-cdn.nosdn.127.net/cb776e6995f1c703706cf8c4c39a7520.png",
}


class IconParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.icons: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        values = {key.lower(): value or "" for key, value in attrs}
        rel = values.get("rel", "").lower()
        href = values.get("href", "").strip()
        if href and "icon" in rel:
            self.icons.append((href, rel, values.get("sizes", "")))


def request_bytes(url: str) -> tuple[bytes, str, str]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("asset exceeds 4 MB")
        content_type = response.headers.get_content_type().lower()
        return data, content_type, response.geturl()


def data_uri_bytes(uri: str) -> tuple[bytes, str, str]:
    header, payload = uri.split(",", 1)
    content_type = header[5:].split(";", 1)[0] or "application/octet-stream"
    if ";base64" in header:
        data = base64.b64decode(payload)
    else:
        data = urllib.parse.unquote_to_bytes(payload)
    return data, content_type, "embedded in official homepage"


def icon_score(item: tuple[str, str, str]) -> int:
    href, rel, sizes = item
    lowered = href.lower()
    score = 0
    if "apple-touch-icon" in rel:
        score += 30
    if lowered.endswith(".svg") or "svg" in lowered:
        score += 24
    if lowered.endswith(".png") or "png" in lowered:
        score += 18
    dimensions = [int(value) for value in re.findall(r"\d+", sizes)]
    if dimensions:
        score += min(max(dimensions), 512) // 16
    if "32x32" in sizes or "16x16" in sizes:
        score -= 8
    return score


def discover_icon(page_url: str) -> tuple[bytes, str, str]:
    html_bytes, _, resolved_page = request_bytes(page_url)
    parser = IconParser()
    parser.feed(html_bytes.decode("utf-8", errors="replace"))
    candidates = sorted(parser.icons, key=icon_score, reverse=True)
    candidates.append(("/favicon.ico", "icon", ""))
    errors: list[str] = []
    for href, _, _ in candidates:
        try:
            if href.startswith("data:"):
                return data_uri_bytes(href)
            return request_bytes(urllib.parse.urljoin(resolved_page, href))
        except Exception as exc:  # noqa: BLE001 - try the next official icon candidate
            errors.append(f"{href}: {exc}")
    raise RuntimeError("; ".join(errors))


def normalize_asset(data: bytes, content_type: str) -> tuple[bytes, str]:
    stripped = data.lstrip()
    if content_type == "image/svg+xml" or stripped.startswith(b"<svg") or b"<svg" in stripped[:500]:
        return data, "image/svg+xml"
    if content_type.startswith("text/") or stripped.startswith((b"<!DOCTYPE html", b"<html")):
        raise ValueError(f"unexpected content type {content_type}")
    with Image.open(io.BytesIO(data)) as image:
        image.seek(0)
        image.thumbnail((256, 256), Image.Resampling.LANCZOS)
        rgba = image.convert("RGBA")
        output = io.BytesIO()
        rgba.save(output, format="PNG", optimize=True)
        return output.getvalue(), "image/png"


def svg_wrapper(data: bytes, content_type: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<image x="4" y="4" width="92" height="92" preserveAspectRatio="xMidYMid meet" '
        f'href="data:{content_type};base64,{encoded}"/>'
        "</svg>\n"
    )


def build_logo(company_id: str, page_url: str) -> tuple[str, dict[str, str]]:
    asset_url = PINNED_ASSETS.get(company_id)
    if asset_url:
        raw, content_type, resolved_asset = request_bytes(asset_url)
        if company_id == "openai":
            archive_path = "OpenAI-logos/SVGs/OAI_OpenAI-Blossom_Black.svg"
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                raw = archive.read(archive_path)
            content_type = "image/svg+xml"
            resolved_asset = f"{resolved_asset}#{archive_path}"
    else:
        raw, content_type, resolved_asset = discover_icon(page_url)
    normalized, normalized_type = normalize_asset(raw, content_type)
    output_path = OUTPUT_DIR / f"{company_id}.svg"
    output_path.write_text(svg_wrapper(normalized, normalized_type), encoding="utf-8")
    return company_id, {
        "official_page": page_url,
        "asset_source": resolved_asset,
    }


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, str]] = {}
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(build_logo, company_id, page_url): company_id
            for company_id, page_url in COMPANY_PAGES.items()
        }
        for future in as_completed(futures):
            company_id = futures[future]
            try:
                built_id, metadata = future.result()
                manifest[built_id] = metadata
                print(f"{built_id}: {metadata['asset_source']}", flush=True)
            except Exception as exc:  # noqa: BLE001 - report all companies at once
                failures.append(f"{company_id}: {exc}")
    if failures:
        raise SystemExit("Could not build all official logos:\n" + "\n".join(failures))
    (OUTPUT_DIR / "sources.json").write_text(
        json.dumps(dict(sorted(manifest.items())), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(manifest)} official logos to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()

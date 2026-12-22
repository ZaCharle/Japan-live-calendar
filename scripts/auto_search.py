import email.utils
import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup

try:
    from googlenewsdecoder import gnewsdecoder as _decode_gnews
except Exception:
    try:
        from googlenewsdecoder import new_decoderv1 as _decode_gnews
    except Exception:
        _decode_gnews = None

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None

ARTISTS_FILE = Path("artists.json")
DATA_FILE = Path("concerts.json")
JST = timezone(timedelta(hours=9))

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en;q=0.8",
}

LIVE_KEYWORDS = (
    "ツアー", "tour", "ライブ", "live", "公演", "ワンマン", "追加公演",
    "ドーム", "アリーナ", "武道館", "スタジアム", "ホール", "フェス", "周年", "20th", "10th"
)

# 跳过回顾、榜单、映像发行、电影上映、电视播出、MV 等非新巡演官宣
SKIP_TITLE_KEYWORDS = (
    "ライブレポート", "ライブレポ", "レポ】", "完走", "千秋楽", "振り返",
    "サプライズ登場", "映画館", "上映会", "限定上映", "ディレイビューイング",
    "ライブビューイング", "blu-ray", "dvd", "最新号", "インタビュー", "軌跡",
    "対談", "ダイジェスト", "チャート", "放送決定", "映像作品", "ライブ映像",
    "ライヴ映像", "過去ライヴ", "主題歌", "mv公開", "ミュージックビデオ", "グッズ"
)

ANNOUNCE_BOOST_KEYWORDS = (
    "追加公演", "開催決定", "ツアー開催", "ツアー決定", "ワンマン", "日程", "スケジュール", "2days", "発表"
)

TICKET_ONLY_LINE = (
    "受付期間", "先行受付", "抽選受付", "一般発売", "販売開始", "申込期間",
    "応募期間", "締切", "当落", "発売日", "リリース日", "配信開始", "放送日時", "オンエア"
)

OVERSEAS_VENUE_WORDS = (
    "バンコク", "ラジャマンガラ", "タイ", "ソウル", "台北", "香港", "上海",
    "シンガポール", "ジャカルタ", "マニラ", "ニューヨーク", "ロサンゼルス", "ロンドン", "パリ"
)

FAST_DOMAINS = (
    "oricon.co.jp", "mikiki.tokyo.jp", "barks.jp", "ototoy.jp",
    "spice.eplus.jp", "billboard-japan.com", "thefirsttimes.jp",
    "realsound.jp", "skream.jp", "bezzy.jp", "prtimes.jp", "prtimes.com"
)
BROWSER_DOMAINS = ("natalie.mu", "rockinon.com")
ALL_PARSE_DOMAINS = FAST_DOMAINS + BROWSER_DOMAINS

FAST_SOURCES = (
    "オリコン", "oricon", "mikiki", "barks", "ototoy", "spice",
    "billboard", "first times", "realsound", "リアルサウンド", "skream", "bezzy"
)
BROWSER_SOURCES = ("ナタリー", "rockin", "ロッキン")

IGNORE_LINK_DOMAINS = (
    "natalie.mu", "twitter.com", "x.com", "instagram.com", "facebook.com",
    "youtube.com", "youtu.be", "tiktok.com", "line.me", "open.spotify.com",
    "music.apple.com", "amazon.co.jp", "tower.jp", "hmv.co.jp", "google.com",
    "yahoo.co.jp", "oricon.co.jp", "ototoy.jp", "barks.jp", "mikiki.tokyo.jp",
    "realsound.jp", "thefirsttimes.jp", "bezzy.jp", "skream.jp"
)

PREF_LIST = [
    ("北海道", "北海道"), ("東京都", "東京"), ("大阪府", "大阪"), ("京都府", "京都"),
    ("青森県", "青森"), ("岩手県", "岩手"), ("宮城県", "宮城"), ("秋田県", "秋田"),
    ("山形県", "山形"), ("福島県", "福島"), ("茨城県", "茨城"), ("栃木県", "栃木"),
    ("群馬県", "群馬"), ("埼玉県", "埼玉"), ("千葉県", "千葉"), ("神奈川県", "神奈川"),
    ("新潟県", "新潟"), ("富山県", "富山"), ("石川県", "石川"), ("福井県", "福井"),
    ("山梨県", "山梨"), ("長野県", "長野"), ("岐阜県", "岐阜"), ("静岡県", "静岡"),
    ("愛知県", "愛知"), ("三重県", "三重"), ("滋賀県", "滋賀"), ("兵庫県", "兵庫"),
    ("奈良県", "奈良"), ("和歌山県", "和歌山"), ("鳥取県", "鳥取"), ("島根県", "島根"),
    ("岡山県", "岡山"), ("広島県", "広島"), ("山口県", "山口"), ("徳島県", "徳島"),
    ("香川県", "香川"), ("愛媛県", "愛媛"), ("高知県", "高知"), ("福岡県", "福岡"),
    ("佐賀県", "佐賀"), ("長崎県", "長崎"), ("熊本県", "熊本"), ("大分県", "大分"),
    ("宮崎県", "宮崎"), ("鹿児島県", "鹿児島"), ("沖縄県", "沖縄"),
]
PREF_SHORT = [short for _, short in PREF_LIST]
PREF_TO_SHORT = {full: short for full, short in PREF_LIST}
for s in PREF_SHORT:
    PREF_TO_SHORT[s] = s

PREF_FULL_REGEX = re.compile(
    r"(?:" + "|".join(re.escape(full) for full, _ in PREF_LIST) + r"|"
    + "|".join(re.escape(short) + r"(?=[・\s/])" for short in PREF_SHORT) + r")"
)

KNOWN_VENUE_REGION = {
    "東京ドーム": "東京", "日本武道館": "東京", "有明アリーナ": "東京",
    "国立代々木競技場 第一体育館": "東京", "国立代々木競技場第一体育館": "東京", "国立代々木競技場": "東京",
    "東京ガーデンシアター": "東京", "立川ステージガーデン": "東京", "SGCホール有明": "東京",
    "Zepp DiverCity": "東京", "Zepp Haneda": "東京", "Zepp Shinjuku": "東京",
    "NHKホール": "東京", "東京国際フォーラム": "東京", "国立競技場": "東京",
    "京セラドーム大阪": "大阪", "大阪城ホール": "大阪", "Asueアリーナ大阪": "大阪",
    "フェスティバルホール": "大阪", "ヤンマースタジアム長居": "大阪",
    "Zepp Osaka Bayside": "大阪", "Zepp Namba": "大阪", "なんばHatch": "大阪",
    "横浜アリーナ": "神奈川", "Kアリーナ横浜": "神奈川", "K-Arena Yokohama": "神奈川",
    "ぴあアリーナMM": "神奈川", "日産スタジアム": "神奈川", "横浜スタジアム": "神奈川",
    "Billboard Live YOKOHAMA": "神奈川", "ビルボードライブ横浜": "神奈川",
    "さいたまスーパーアリーナ": "埼玉", "ベルーナドーム": "埼玉",
    "幕張メッセ": "千葉", "ららアリーナ 東京ベイ": "千葉", "LaLa arena TOKYO-BAY": "千葉",
    "ZOZOマリンスタジアム": "千葉",
    "バンテリンドーム ナゴヤ": "愛知", "バンテリンドーム": "愛知",
    "ポートメッセなごや": "愛知", "日本ガイシホール": "愛知", "クロコくんホール": "愛知",
    "愛知県芸術劇場": "愛知", "IGアリーナ": "愛知", "Zepp Nagoya": "愛知",
    "GLION ARENA KOBE": "兵庫", "ワールド記念ホール": "兵庫", "神戸国際会館": "兵庫",
    "マリンメッセ福岡 A館": "福岡", "マリンメッセ福岡 B館": "福岡", "マリンメッセ福岡": "福岡",
    "みずほPayPayドーム福岡": "福岡", "みずほPayPayドーム": "福岡", "福岡サンパレス": "福岡",
    "Zepp Fukuoka": "福岡",
    "北海きたえーる": "北海道", "真駒内セキスイハイムアイスアリーナ": "北海道",
    "札幌ドーム": "北海道", "大和ハウス プレミストドーム": "北海道", "Zepp Sapporo": "北海道",
    "セキスイハイムスーパーアリーナ": "宮城", "ゼビオアリーナ仙台": "宮城", "仙台サンプラザホール": "宮城",
    "広島グリーンアリーナ": "広島", "サンドーム福井": "福井", "朱鷺メッセ": "新潟",
    "静岡エコパアリーナ": "静岡", "あなぶきアリーナ香川": "香川", "沖縄サントリーアリーナ": "沖縄",
    "長野ビッグハット": "長野", "盛岡タカヤアリーナ": "岩手",
}
KNOWN_VENUES_SORTED = sorted(KNOWN_VENUE_REGION.keys(), key=len, reverse=True)

# 均针对 NFKC 归一化后的文本匹配（全角括号/数字已转为半角）
DATE_FULL_RANGE_RE = re.compile(
    r"(202[6-9])\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*[、・,/&と~〜\-]\s*(\d{1,2})\s*日?"
)
DATE_FULL_RE = re.compile(r"(202[6-9])\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*日?")
DATE_MD_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[、・,/&と~〜\-]\s*(\d{1,2})\s*日"
)
DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[月/]\s*(\d{1,2})\s*日?")
WEEKDAY_LEAD_RE = re.compile(r"^\s*[(\[【][月火水木金土日祝・/]+?[)\]】]")
EXTRA_DAY_RE = re.compile(
    r"^\s*[、・,/&と~〜\-]\s*(?:(\d{1,2})\s*[月/]\s*)?(\d{1,2})(?:\s*日|\s*[(\[【][月火水木金土日祝・/]+?[)\]】])(?:\s*[(\[【][月火水木金土日祝・/]+?[)\]】])?"
)
TIME_RE = re.compile(
    r"(?:開場|OPEN)\s*:?\s*(\d{1,2}:\d{2}).{0,18}?(?:開演|START)\s*:?\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
VENUE_EXTRACT_RE = re.compile(
    r"([^\s、。・「」\[\]【】():にでのをはが]{2,28}?(?:ドーム|アリーナ|ホール|スタジアム|メッセ|会館|劇場|体育館|"
    r"ガーデン|Zepp[^\s、。]*|Billboard[^\s、。]*|QUATTRO|シアター|展示館|センター|きたえーる|"
    r"ビッグハット|ハレノワ|hitaru|サンパレス|歌劇座|グランシアタ|武道館|城ホール))",
    re.IGNORECASE,
)


class BrowserFetcher:
    """仅在 requests 遭遇 403/405 时懒加载 Playwright Chromium，并等待 WAF 跳转完成"""
    def __init__(self):
        self._pw = None
        self._browser = None

    def get_html(self, url: str) -> str | None:
        if sync_playwright is None:
            return None
        try:
            if self._browser is None:
                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch(
                    headless=True,
                    args=["--disable-blink-features=AutomationControlled"],
                )
            context = self._browser.new_context(
                user_agent=HEADERS["User-Agent"],
                locale="ja-JP",
                viewport={"width": 1280, "height": 800},
            )
            page = context.new_page()
            page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            page.goto(url, wait_until="domcontentloaded", timeout=25000)

            selector = ".NA_article_body" if "natalie.mu" in url else "article, main"
            try:
                page.wait_for_selector(selector, timeout=14000)
            except Exception:
                try:
                    page.wait_for_load_state("networkidle", timeout=6000)
                except Exception:
                    pass

            html = page.content()
            title = (page.title() or "").strip()
            context.close()
            if len(html) < 2500 or not title:
                print(f"  [PW BLOCKED/EMPTY] ({url}) len={len(html)} title={title!r}")
                return None
            return html
        except Exception as exc:
            print(f"  [PW ERR] ({url}): {exc}")
            return None

    def close(self):
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"[\s・\-_!?「」『』()\[\]【】]+", "", s).lower()


def valid_future_date(y: int, m: int, d: int, today_str: str) -> str | None:
    try:
        dt = datetime(y, m, d)
    except ValueError:
        return None
    s = dt.strftime("%Y-%m-%d")
    if s < today_str or y > 2028:
        return None
    return s


def decode_gnews_url(url: str) -> str:
    if "news.google.com" not in url or _decode_gnews is None:
        return url
    try:
        res = _decode_gnews(url, interval=1.0)
        if isinstance(res, dict) and (res.get("success") or res.get("status")) and res.get("decoded_url"):
            return res["decoded_url"]
    except Exception as exc:
        print(f"  [DECODE ERR] {exc}")
    return url


def clean_venue_tail(text: str) -> str:
    s = re.sub(r"^[\s・/:\-にでのをはが]+", "", text).strip()
    cut_patterns = [
        r"この予定をカレンダーに登録する.*",
        r"(?:開場|OPEN|開演|START)\s*:?\s*\d{1,2}:\d{2}.*",
        r"[※*].*",
        r"(?:料金|チケット|前売|出演|ゲスト|詳細|問|INFO|登録|にて開催|で開催|公演を|を行う).*",
        r"https?://.*",
    ]
    for pat in cut_patterns:
        s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s{2,}.*$", "", s).strip()
    return s.rstrip("・/、。-:にで ")


def find_venue_and_region(chunk: str) -> tuple[str, str]:
    if not chunk:
        return "", ""
    low = chunk.lower()
    for vname in KNOWN_VENUES_SORTED:
        if vname.lower() in low:
            return vname, KNOWN_VENUE_REGION[vname]

    pm = PREF_FULL_REGEX.search(chunk)
    if pm:
        region = PREF_TO_SHORT.get(pm.group(0), pm.group(0))
        venue = clean_venue_tail(chunk[pm.end():])
        if 2 <= len(venue) <= 40 and "。" not in venue and not any(o in venue for o in OVERSEAS_VENUE_WORDS):
            return venue, region

    vm = VENUE_EXTRACT_RE.search(chunk)
    if vm:
        venue = clean_venue_tail(vm.group(1))
        if 2 <= len(venue) <= 36 and not any(o in venue for o in OVERSEAS_VENUE_WORDS):
            region = next((p for p in PREF_SHORT if p in chunk), "")
            if region:
                return venue, region

    return "", ""


def extract_special_site(soup: BeautifulSoup, fallback_url: str) -> str:
    for a in soup.select("article a[href^='http'], .NA_article_body a[href^='http'], main a[href^='http']"):
        href = (a.get("href") or "").strip()
        host = urlparse(href).netloc.lower()
        if not host or any(d in host for d in IGNORE_LINK_DOMAINS):
            continue
        txt = a.get_text(" ", strip=True).lower()
        if any(w in href.lower() or w in txt for w in ("tour", "live", "feature", "special", "特設", "公式", "schedule", "pwt")):
            return href
    return fallback_url


def extract_block_lines(body: BeautifulSoup) -> list[str]:
    for br in body.find_all("br"):
        br.replace_with("\n")
    lines = []
    block_tags = ("p", "li", "tr", "dd", "dt", "h1", "h2", "h3", "h4", "div")
    for el in body.find_all(block_tags):
        if el.name == "div" and el.find(block_tags):
            continue
        raw = el.get_text(" ", strip=False)
        for seg in raw.splitlines():
            clean = unicodedata.normalize("NFKC", seg)
            clean = re.sub(r"[ \t\r\f\v]+", " ", clean).strip()
            if clean:
                lines.append(clean)
    return lines


def extract_dates_from_line(line: str, current_year: int, today_str: str, allow_rollover: bool) -> tuple[list[str], str, str, int]:
    dates = []
    before, after = "", ""
    new_year = current_year

    m = DATE_FULL_RANGE_RE.search(line)
    if m:
        y, mo, d1, d2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        new_year = y
        for d in (d1, d2):
            ds = valid_future_date(y, mo, d, today_str)
            if ds:
                dates.append(ds)
        return dates, line[:m.start()], line[m.end():], new_year

    m = DATE_FULL_RE.search(line)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        new_year = y
        ds = valid_future_date(y, mo, d, today_str)
        if ds:
            dates.append(ds)
        before, after = line[:m.start()], line[m.end():]
    else:
        m = DATE_MD_RANGE_RE.search(line)
        if m:
            mo, d1, d2 = int(m.group(1)), int(m.group(2)), int(m.group(3))
            use_y = current_year
            if not valid_future_date(use_y, mo, d1, today_str) and allow_rollover:
                use_y = current_year + 1
            for d in (d1, d2):
                ds = valid_future_date(use_y, mo, d, today_str)
                if ds:
                    dates.append(ds)
            return dates, line[:m.start()], line[m.end():], use_y

        m = DATE_MD_RE.search(line)
        if m:
            mo, d = int(m.group(1)), int(m.group(2))
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                return [], "", "", current_year
            use_y = current_year
            ds = valid_future_date(use_y, mo, d, today_str)
            if not ds and allow_rollover:
                use_y = current_year + 1
                ds = valid_future_date(use_y, mo, d, today_str)
            if ds:
                dates.append(ds)
                new_year = use_y
            before, after = line[:m.start()], line[m.end():]

    if not dates:
        return [], "", "", new_year

    after = WEEKDAY_LEAD_RE.sub("", after)
    base_y, base_m = int(dates[0][:4]), int(dates[0][5:7])
    while True:
        em = EXTRA_DAY_RE.match(after)
        if not em:
            break
        e_m = int(em.group(1)) if em.group(1) else base_m
        e_d = int(em.group(2))
        ds2 = valid_future_date(base_y, e_m, e_d, today_str)
        if ds2:
            dates.append(ds2)
            base_m = e_m
        after = after[em.end():]

    return dates, before, after, new_year


def parse_article_events(
    article_url: str,
    artist_name: str,
    fallback_title: str,
    today_str: str,
    fetcher: BrowserFetcher,
) -> tuple[list[dict], str]:
    events = []
    special_site = article_url
    html = None

    try:
        resp = requests.get(article_url, headers=HEADERS, timeout=15)
        if resp.status_code in (403, 405):
            html = fetcher.get_html(article_url)
        else:
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            html = resp.text
    except Exception as exc:
        print(f"  [FETCH ERR] ({article_url}): {exc}")
        html = fetcher.get_html(article_url)

    if not html:
        return [], special_site

    try:
        soup = BeautifulSoup(html, "html.parser")
        special_site = extract_special_site(soup, article_url)

        body = (
            soup.select_one(".NA_article_body")
            or soup.select_one("article")
            or soup.select_one("main")
            or soup
        )
        for tag in body(["script", "style", "noscript", "aside", "nav", "footer"]):
            tag.decompose()

        lines = extract_block_lines(body)
        if len(lines) < 3:
            print(f"  [EMPTY BODY] ({article_url}) lines={len(lines)}")
            return [], special_site

        full_text = "\n".join(lines)
        base_year = int(today_str[:4])
        allow_rollover = any(tok in full_text for tok in (str(base_year + 1), str(base_year + 2), "来年"))

        current_year = base_year
        current_tour = fallback_title[:65]
        seen_local = set()
        debug_date_lines = []

        for i, line in enumerate(lines):
            ym = re.search(r"(202[6-9])\s*年", line)
            if ym:
                current_year = int(ym.group(1))
            elif "来年" in line and current_year == base_year:
                current_year = base_year + 1

            if len(line) <= 72 and any(k in line.lower() for k in ("tour", "ツアー", "live", "ライブ", "公演", "anniversary", "20th", "10th")):
                if not DATE_FULL_RE.search(line) and "。" not in line and not line.startswith(("関連", "おすすめ", "人気")):
                    current_tour = line

            if any(tk in line for tk in TICKET_ONLY_LINE):
                continue

            dates_found, before, after, current_year = extract_dates_from_line(
                line, current_year, today_str, allow_rollover
            )
            if not dates_found:
                continue

            debug_date_lines.append(line[:110])

            prev_line = lines[i - 1] if i > 0 else ""
            next_line = lines[i + 1] if i + 1 < len(lines) else ""
            if DATE_FULL_RE.search(next_line) or DATE_MD_RE.search(next_line):
                next_line = ""
            if DATE_FULL_RE.search(prev_line) or DATE_MD_RE.search(prev_line) or len(prev_line) > 55:
                prev_line = ""

            venue, region = "", ""
            for chunk in (after, before, next_line, prev_line):
                venue, region = find_venue_and_region(chunk)
                if venue and region:
                    break

            if not (venue and region):
                continue

            time_window = " ".join(lines[i:min(i + 3, len(lines))])
            tm = TIME_RE.search(time_window)
            time_str = f"開場 {tm.group(1)} / 開演 {tm.group(2)}" if tm else "详见特設サイト"

            for ds in dates_found:
                if ds in seen_local:
                    continue
                seen_local.add(ds)
                events.append({
                    "artist": artist_name,
                    "tour": current_tour,
                    "date": ds,
                    "region": region,
                    "venue": venue,
                    "time": time_str,
                    "url": special_site,
                })

        if not events and debug_date_lines:
            print(f"    [DEBUG-MISS] 未配对到日本场馆，示例行: {debug_date_lines[:2]}")
    except Exception as exc:
        print(f"  [PARSE ERR] ({article_url}): {exc}")

    return events, special_site


def fetch_google_news_rss(query: str, limit: int = 10) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=ja&gl=JP&ceid=JP:ja"
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for item in root.findall("./channel/item")[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = (source_el.text or "Google News JP").strip() if source_el is not None else "Google News JP"
            if not any(k in title.lower() for k in LIVE_KEYWORDS):
                continue
            pub_date = ""
            if pub_raw:
                try:
                    pub_date = email.utils.parsedate_to_datetime(pub_raw).astimezone(JST).strftime("%Y-%m-%d")
                except Exception:
                    pub_date = ""
            clean_title = re.sub(r"\s*[-–—]\s*[^-–—]{2,30}$", "", title).strip()
            items.append({
                "title": clean_title or title,
                "source": source,
                "published_at": pub_date,
                "url": link,
            })
    except Exception as exc:
        print(f"  [WARN] Google News RSS 失败: {exc}")
    return items


def build_artist_tokens(name: str, aliases: list[str]) -> list[str]:
    tokens = []
    for raw in [name] + list(aliases or []):
        raw = raw.strip()
        if not raw:
            continue
        tokens.append(raw)
        nospace = re.sub(r"[\s ]+", "", raw)
        if nospace != raw:
            tokens.append(nospace)
    return list(dict.fromkeys(tokens))


def source_priority(source: str, title: str) -> int:
    s = (source or "").lower()
    t = (title or "").lower()
    boost = -2 if any(k in t for k in ANNOUNCE_BOOST_KEYWORDS) else 0
    if any(k in s for k in FAST_SOURCES):
        return 2 + boost
    if any(k in s for k in BROWSER_SOURCES):
        return 3 + boost
    return 6


def main():
    now_jst = datetime.now(JST)
    today_str = now_jst.strftime("%Y-%m-%d")

    if not ARTISTS_FILE.exists():
        raise FileNotFoundError("缺少 artists.json")

    artists_cfg = json.loads(ARTISTS_FILE.read_text(encoding="utf-8"))
    if DATA_FILE.exists():
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    else:
        data = {"updated_at": "", "artists": [], "events": [], "news_alerts": []}

    # 按 (artist, date) 清理既有同日重复项，优先保留场馆名更完整的记录
    dedup_map = {}
    for ev in data.get("events", []):
        k = (ev["artist"], ev["date"])
        if k not in dedup_map or len(ev.get("venue", "")) > len(dedup_map[k].get("venue", "")):
            dedup_map[k] = ev
    existing_events = list(dedup_map.values())
    existing_keys = set(dedup_map.keys())

    fetcher = BrowserFetcher()
    all_alerts = []
    added_total = 0

    try:
        for item in artists_cfg:
            name = item["name"].strip()
            aliases = item.get("aliases") or []
            tokens = build_artist_tokens(name, aliases)
            norm_tokens = [norm_text(t) for t in tokens if len(norm_text(t)) >= 2]

            name_expr = " OR ".join(f'"{t}"' for t in tokens[:2])
            query = f"({name_expr}) (ツアー OR ライブ OR ワンマン OR 追加公演 OR 公演) when:60d"
            hits = fetch_google_news_rss(query, limit=10)

            filtered_hits = [h for h in hits if any(tok in norm_text(h["title"]) for tok in norm_tokens)]
            filtered_hits.sort(key=lambda h: (
                source_priority(h["source"], h["title"]),
                -(int(h["published_at"].replace("-", "")) if re.match(r"\d{4}-\d{2}-\d{2}", h["published_at"]) else 0)
            ))

            seen_titles = set()
            decoded_count = 0
            parsed_count = 0
            artist_added = 0

            for art in filtered_hits:
                t_key = norm_text(art["title"])[:20]
                if t_key in seen_titles:
                    continue
                seen_titles.add(t_key)

                final_url = art["url"]
                extracted = []
                is_skip_title = any(k in art["title"].lower() for k in SKIP_TITLE_KEYWORDS)
                prio = source_priority(art["source"], art["title"])

                if not is_skip_title and prio <= 4 and decoded_count < 3 and "news.google.com" in final_url:
                    decoded_count += 1
                    decoded = decode_gnews_url(final_url)
                    if decoded != final_url:
                        print(f"  [DECODE OK] {name} -> {decoded}")
                        final_url = decoded

                host = urlparse(final_url).netloc.lower()
                if not is_skip_title and parsed_count < 3 and any(dom in host for dom in ALL_PARSE_DOMAINS):
                    parsed_count += 1
                    extracted, special_site = parse_article_events(
                        final_url, name, art["title"], today_str, fetcher
                    )
                    print(f"  [PARSE] {name} | {host} -> 提取 {len(extracted)} 场 | {art['title'][:36]}")
                    if special_site:
                        final_url = special_site

                    for ev in extracted:
                        key = (ev["artist"], ev["date"])
                        if key not in existing_keys:
                            existing_events.append(ev)
                            existing_keys.add(key)
                            artist_added += 1
                            added_total += 1
                    time.sleep(0.4)

                all_alerts.append({
                    "artist": name,
                    "title": art["title"],
                    "source": art["source"],
                    "published_at": art["published_at"] or today_str,
                    "url": final_url,
                    "extracted_count": len(extracted),
                })

            print(f"[OK] {name}: 情报 {len(seen_titles)} 条，解码 {decoded_count} 条，精析 {parsed_count} 篇，新增 {artist_added} 场")
            time.sleep(1.1)
    finally:
        fetcher.close()

    dedup_alerts = []
    seen_alert_keys = set()
    for al in sorted(all_alerts, key=lambda x: x.get("published_at", ""), reverse=True):
        key = (al["artist"], norm_text(al["title"])[:22])
        if key in seen_alert_keys:
            continue
        seen_alert_keys.add(key)
        dedup_alerts.append(al)

    existing_events.sort(key=lambda x: (x["date"], x["artist"]))

    merged_artists = [
        {
            "name": a["name"],
            "aliases": a.get("aliases", []),
            "color": a.get("color", "#284b7a"),
            "note": a.get("note", ""),
        }
        for a in artists_cfg
    ]

    output = {
        "updated_at": now_jst.strftime("%Y-%m-%d %H:%M JST"),
        "artists": merged_artists,
        "events": existing_events,
        "news_alerts": dedup_alerts[:60],
    }

    DATA_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"全部完成：本次自动写入日历 {added_total} 场新演出，总计 {len(existing_events)} 场。")


if __name__ == "__main__":
    main()

import email.utils
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

try:
    from googlenewsdecoder import gnewsdecoder as _decode_gnews
except Exception:
    try:
        from googlenewsdecoder import new_decoderv1 as _decode_gnews
    except Exception:
        _decode_gnews = None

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

NON_CONCERT_NOISE = (
    "発売", "リリース", "配信", "先行", "受付", "抽選", "当落", "申込",
    "締切", "放送", "オンエア", "上映", "公開", "予約", "販売開始", "一般発売", "生年月日"
)

OVERSEAS_NOISE = (
    "バンコク", "タイ・", "タイ ", "韓国", "ソウル", "台北", "台湾", "香港",
    "上海", "シンガポール", "ジャカルタ", "マニラ", "クアラルンプール", "ニューヨーク",
    "ロサンゼルス", "ロンドン", "パリ", "ベルリン", "アメリカ", "ヨーロッパ", "メキシコ"
)

PREFERRED_DOMAINS = (
    "natalie.mu", "ototoy.jp", "mikiki.tokyo.jp", "barks.jp",
    "rockinon.com", "skream.jp", "spice.eplus.jp", "billboard-japan.com",
    "oricon.co.jp", "realsound.jp", "bezzy.jp", "thefirsttimes.jp"
)

IGNORE_LINK_DOMAINS = (
    "natalie.mu", "twitter.com", "x.com", "instagram.com", "facebook.com",
    "youtube.com", "youtu.be", "tiktok.com", "line.me", "open.spotify.com",
    "music.apple.com", "amazon.co.jp", "tower.jp", "hmv.co.jp", "google.com",
    "yahoo.co.jp", "oricon.co.jp", "ototoy.jp", "barks.jp", "mikiki.tokyo.jp",
    "bing.com", "microsoft.com"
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
    + "|".join(re.escape(short) + r"(?=[・\s/ ])" for short in PREF_SHORT) + r")"
)

# 省略都道府县时，根据日本主流场馆名反推地区
KNOWN_VENUE_REGION = {
    "東京ドーム": "東京", "日本武道館": "東京", "有明アリーナ": "東京",
    "国立代々木競技場": "東京", "東京ガーデンシアター": "東京", "立川ステージガーデン": "東京",
    "SGCホール有明": "東京", "Zepp DiverCity": "東京", "Zepp Haneda": "東京",
    "Zepp Shinjuku": "東京", "NHKホール": "東京", "東京国際フォーラム": "東京",
    "京セラドーム大阪": "大阪", "大阪城ホール": "大阪", "Asueアリーナ大阪": "大阪",
    "フェスティバルホール": "大阪", "ヤンマースタジアム長居": "大阪", "Zepp Osaka Bayside": "大阪",
    "Zepp Namba": "大阪", "横浜アリーナ": "神奈川", "Kアリーナ横浜": "神奈川",
    "K-Arena Yokohama": "神奈川", "ぴあアリーナMM": "神奈川", "日産スタジアム": "神奈川",
    "さいたまスーパーアリーナ": "埼玉", "ベルーナドーム": "埼玉",
    "幕張メッセ": "千葉", "ららアリーナ": "千葉", "LaLa arena": "千葉", "ZOZOマリンスタジアム": "千葉",
    "バンテリンドーム": "愛知", "ポートメッセなごや": "愛知", "日本ガイシホール": "愛知",
    "クロコくんホール": "愛知", "愛知県芸術劇場": "愛知", "Zepp Nagoya": "愛知",
    "GLION ARENA KOBE": "兵庫", "ワールド記念ホール": "兵庫", "神戸国際会館": "兵庫",
    "マリンメッセ福岡": "福岡", "みずほPayPayドーム": "福岡", "福岡サンパレス": "福岡", "Zepp Fukuoka": "福岡",
    "北海きたえーる": "北海道", "真駒内セキスイハイム": "北海道", "札幌ドーム": "北海道",
    "大和ハウス プレミストドーム": "北海道", "Zepp Sapporo": "北海道",
    "セキスイハイムスーパーアリーナ": "宮城", "ゼビオアリーナ仙台": "宮城", "仙台サンプラザ": "宮城",
    "広島グリーンアリーナ": "広島", "サンドーム福井": "福井", "朱鷺メッセ": "新潟",
    "静岡エコパアリーナ": "静岡", "あなぶきアリーナ香川": "香川", "沖縄サントリーアリーナ": "沖縄",
}

DATE_FULL_RE = re.compile(r"(202[6-9])\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*日?")
DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[月./]\s*(\d{1,2})\s*日?\s*[（(\[【][月火水木金土日祝]")
WEEKDAY_LEAD_RE = re.compile(r"^\s*[（(\[【][月火水木金土日祝・/]+?[）)\]】]")
EXTRA_DAY_RE = re.compile(
    r"^\s*[、・,/＆&]\s*(?:(\d{1,2})\s*[月./]\s*)?(\d{1,2})\s*日?(?:\s*[（(\[【][月火水木金土日祝・/]+?[）)\]】])?"
)
TIME_RE = re.compile(
    r"(?:開場|OPEN)\s*[:：]?\s*(\d{1,2}:\d{2}).{0,18}?(?:開演|START)\s*[:：]?\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
VENUE_EXTRACT_RE = re.compile(
    r"([^\s、。・「」\[\]【】()（）:：]{2,28}?(?:ドーム|アリーナ|ホール|スタジアム|メッセ|会館|劇場|体育館|"
    r"ガーデン|Zepp[^\s、。]*|Billboard[^\s、。]*|QUATTRO|シアター|展示館|センター|きたえーる|"
    r"ビッグハット|ハレノワ|hitaru|サンパレス|歌劇座|グランシアタ|武道館|城ホール))",
    re.IGNORECASE,
)


def norm_text(s: str) -> str:
    return re.sub(r"[\s ]+", "", s or "").lower()


def valid_future_date(y: int, m: int, d: int, today_str: str) -> str | None:
    try:
        dt = datetime(y, m, d)
    except ValueError:
        return None
    s = dt.strftime("%Y-%m-%d")
    if s < today_str or y > 2028:
        return None
    return s


def infer_region_from_venue(venue: str) -> str:
    for kw, pref in KNOWN_VENUE_REGION.items():
        if kw.lower() in venue.lower():
            return pref
    for pref in PREF_SHORT:
        if pref in venue:
            return pref
    return ""


def clean_venue_tail(text: str) -> str:
    s = re.sub(r"^[\s ・/：:－\-]+", "", text).strip()
    cut_patterns = [
        r"この予定をカレンダーに登録する.*",
        r"(?:開場|OPEN|開演|START)\s*[:：]?\s*\d{1,2}:\d{2}.*",
        r"[※＊].*",
        r"(?:料金|チケット|前売|出演|ゲスト|詳細|問|INFO|登録|にて開催).*",
        r"https?://.*",
    ]
    for pat in cut_patterns:
        s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s{2,}.*$", "", s).strip()
    return s.rstrip("・/、。-－:： ")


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


def parse_article_events(article_url: str, artist_name: str, fallback_title: str, today_str: str) -> tuple[list[dict], str]:
    events = []
    special_site = article_url
    try:
        resp = requests.get(article_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        special_site = extract_special_site(soup, article_url)

        body = (
            soup.select_one(".NA_article_body")
            or soup.select_one("article")
            or soup.select_one("main")
            or soup
        )
        for tag in body(["script", "style", "noscript", "aside", "nav"]):
            tag.decompose()

        lines = [re.sub(r"\s+", " ", ln).strip() for ln in body.get_text("\n").splitlines()]
        lines = [ln for ln in lines if ln]

        current_year = int(today_str[:4])
        current_tour = fallback_title[:60]
        seen_local = set()

        for i, line in enumerate(lines):
            # 识别排期块上方的巡演标题
            if len(line) <= 70 and any(k in line.lower() for k in ("tour", "ツアー", "live", "ライブ", "公演", "anniversary", "20th", "10th")):
                if not DATE_FULL_RE.search(line) and "。" not in line:
                    current_tour = line

            if any(noise in line for noise in NON_CONCERT_NOISE):
                continue

            # 1) 提取日期（支持单行多日，如 2027年4月14日（水）、15日（木）：東京ドーム）
            dates_found = []
            rest = ""
            dm = DATE_FULL_RE.search(line)
            if dm:
                y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                current_year = y
                ds = valid_future_date(y, mo, d, today_str)
                if ds:
                    dates_found.append(ds)
                rest = line[dm.end():]
            else:
                md = DATE_MD_RE.search(line)
                if md:
                    mo, d = int(md.group(1)), int(md.group(2))
                    ds = valid_future_date(current_year, mo, d, today_str)
                    if ds:
                        dates_found.append(ds)
                    rest = line[md.end():]

            if not dates_found:
                continue

            # 剥离首个日期后的星期，并解析紧随其后的连续日期（如 、15日（木））
            rest = WEEKDAY_LEAD_RE.sub("", rest)
            base_y, base_m = int(dates_found[0][:4]), int(dates_found[0][5:7])
            while True:
                em = EXTRA_DAY_RE.match(rest)
                if not em:
                    break
                e_m = int(em.group(1)) if em.group(1) else base_m
                e_d = int(em.group(2))
                ds2 = valid_future_date(base_y, e_m, e_d, today_str)
                if ds2:
                    dates_found.append(ds2)
                    base_m = e_m
                rest = rest[em.end():]

            next_line = lines[i + 1] if i + 1 < len(lines) else ""
            if DATE_FULL_RE.search(next_line) or DATE_MD_RE.search(next_line):
                next_line = ""
            candidate = (rest + " " + next_line).strip()

            if any(noise in candidate for noise in NON_CONCERT_NOISE):
                continue
            if any(ov in candidate for ov in OVERSEAS_NOISE):
                continue

            # 2) 提取地区与场馆（先按都道府县前缀，再按知名场馆名兜底）
            region = ""
            venue = ""
            pm = PREF_FULL_REGEX.search(candidate)
            if pm:
                region = PREF_TO_SHORT.get(pm.group(0), pm.group(0))
                venue = clean_venue_tail(candidate[pm.end():])
            else:
                vm = VENUE_EXTRACT_RE.search(candidate)
                if vm:
                    venue = clean_venue_tail(vm.group(1))
                    region = infer_region_from_venue(venue)

            if not region or len(venue) < 2 or len(venue) > 42 or "。" in venue:
                continue

            time_window = " ".join(lines[i:min(i + 3, len(lines))])
            tm = TIME_RE.search(time_window)
            time_str = f"開場 {tm.group(1)} / 開演 {tm.group(2)}" if tm else "详见特設サイト"

            for ds in dates_found:
                key = (ds, venue)
                if key in seen_local:
                    continue
                seen_local.add(key)
                events.append({
                    "artist": artist_name,
                    "tour": current_tour,
                    "date": ds,
                    "region": region,
                    "venue": venue,
                    "time": time_str,
                    "url": special_site,
                })
    except Exception as exc:
        print(f"  [WARN] 解析正文失败 ({article_url}): {exc}")

    return events, special_site


def fetch_natalie_recent_articles(pages: int = 3) -> list[dict]:
    """直连音楽ナタリー最新 RSS + 列表前几页（覆盖近 2~3 天全部日音官宣，直出原文 URL）"""
    entries = []
    seen = set()

    # 1) 官方 RSS
    try:
        resp = requests.get("https://natalie.mu/music/feed/news", headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title and link and link not in seen:
                seen.add(link)
                entries.append({"title": title, "url": link, "published_at": ""})
        for entry in root.findall(".//atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            pub = (entry.findtext("atom:updated", default="", namespaces=ns) or "")[:10]
            if title and link and link not in seen:
                seen.add(link)
                entries.append({"title": title, "url": link, "published_at": pub})
    except Exception as exc:
        print(f"[WARN] Natalie RSS 失败: {exc}")

    # 2) 列表页前 N 页
    for p in range(1, pages + 1):
        page_url = "https://natalie.mu/music/news" if p == 1 else f"https://natalie.mu/music/news/list/page/{p}"
        try:
            resp = requests.get(page_url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.select("a[href*='/music/news/']"):
                href = urljoin("https://natalie.mu", a["href"]).split("?")[0]
                if not re.search(r"/music/news/\d+$", href) or href in seen:
                    continue
                title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                if len(title) < 8:
                    continue
                seen.add(href)
                entries.append({"title": title, "url": href, "published_at": ""})
            time.sleep(0.3)
        except Exception as exc:
            print(f"[WARN] Natalie 列表第 {p} 页失败: {exc}")
    return entries


def search_natalie_direct(keyword: str, limit: int = 5) -> list[dict]:
    """直接站内搜索音楽ナタリー（只用艺人名，避免多词 AND 把结果筛空）"""
    url = f"https://natalie.mu/music/search?query={quote_plus(keyword)}"
    results = []
    seen = set()
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.select("a[href*='/music/news/']"):
            href = urljoin("https://natalie.mu", a["href"]).split("?")[0]
            if not re.search(r"/music/news/\d+$", href) or href in seen:
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            if len(title) < 8 or not any(k in title.lower() for k in LIVE_KEYWORDS):
                continue
            seen.add(href)
            results.append({"title": title, "source": "音楽ナタリー", "published_at": "", "url": href})
            if len(results) >= limit:
                break
    except Exception as exc:
        print(f"  [WARN] Natalie 站内搜 ({keyword}) 失败: {exc}")
    return results


def fetch_bing_news_rss(query: str, limit: int = 6) -> list[dict]:
    """Bing News 日本区 RSS：直接返回明文原文 URL（无需解密，无 Google 429）"""
    url = f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss&mkt=ja-JP&setlang=ja"
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for item in root.findall("./channel/item")[:limit]:
            title = (item.findtext("title") or "").strip()
            raw_link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            if not any(k in title.lower() for k in LIVE_KEYWORDS):
                continue

            # 从 Bing 跳转链接的 url= 参数中直接提取真实媒体地址
            qs = parse_qs(urlparse(raw_link).query)
            real_url = qs.get("url", [raw_link])[0]

            pub_date = ""
            if pub_raw:
                try:
                    pub_date = email.utils.parsedate_to_datetime(pub_raw).astimezone(JST).strftime("%Y-%m-%d")
                except Exception:
                    pub_date = ""

            host = urlparse(real_url).netloc.lower()
            source = "音楽ナタリー" if "natalie.mu" in host else (host.replace("www.", "") or "Bing News JP")
            items.append({
                "title": title,
                "source": source,
                "published_at": pub_date,
                "url": real_url,
            })
    except Exception as exc:
        print(f"  [WARN] Bing News RSS 失败: {exc}")
    return items


def fetch_google_news_rss(query: str, limit: int = 5) -> list[dict]:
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


def build_artist_match_tokens(name: str, aliases: list[str]) -> list[str]:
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

    existing_events = data.get("events", [])
    existing_keys = {(e["artist"], e["date"], e["venue"]) for e in existing_events}

    # 通道 1：一次拉取音楽ナタリー最近 3 页 + RSS
    natalie_recent = fetch_natalie_recent_articles(pages=3)
    print(f"[INFO] 音楽ナタリー最新列表获取 {len(natalie_recent)} 篇直连文章")

    all_alerts = []
    added_total = 0

    for item in artists_cfg:
        name = item["name"].strip()
        aliases = item.get("aliases") or []
        tokens = build_artist_match_tokens(name, aliases)
        norm_tokens = [norm_text(t) for t in tokens if len(norm_text(t)) >= 2]

        # 选择最适合日文站点搜索的主关键词（优先不带空格的日文名）
        jp_term = next((t for t in tokens if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", t) and " " not in t), tokens[0])

        candidates = []

        # 来源 A：匹配 Natalie 最新列表（直连 URL）
        for entry in natalie_recent:
            if any(nt in norm_text(entry["title"]) for nt in norm_tokens) and any(k in entry["title"].lower() for k in LIVE_KEYWORDS):
                candidates.append({
                    "title": entry["title"],
                    "source": "音楽ナタリー",
                    "published_at": entry["published_at"] or today_str,
                    "url": entry["url"],
                    "priority": 0,
                })

        # 来源 B：直搜 Natalie 站内（直连 URL）
        for hit in search_natalie_direct(jp_term, limit=4):
            candidates.append({
                "title": hit["title"],
                "source": "音楽ナタリー",
                "published_at": hit["published_at"] or today_str,
                "url": hit["url"],
                "priority": 1,
            })

        # 来源 C：Bing News 日本区 RSS（直出真实媒体 URL，无需解码）
        bing_hits = fetch_bing_news_rss(f'"{jp_term}" (ツアー OR ライブ OR 追加公演 OR ドーム OR アリーナ)', limit=6)
        for hit in bing_hits:
            host = urlparse(hit["url"]).netloc.lower()
            prio = 1 if "natalie.mu" in host else (2 if any(d in host for d in PREFERRED_DOMAINS) else 3)
            candidates.append({
                "title": hit["title"],
                "source": hit["source"],
                "published_at": hit["published_at"] or today_str,
                "url": hit["url"],
                "priority": prio,
            })

        # 来源 D：Google News RSS（补充顶部情报展示）
        name_expr = " OR ".join(f'"{t}"' for t in tokens[:2])
        for hit in fetch_google_news_rss(f"({name_expr}) (ツアー OR ライブ OR ワンマン OR 追加公演) (2026 OR 2027)", limit=4):
            candidates.append({
                "title": hit["title"],
                "source": hit["source"],
                "published_at": hit["published_at"] or today_str,
                "url": hit["url"],
                "priority": 4,
            })

        candidates.sort(key=lambda x: (
            x["priority"],
            -(int(x["published_at"].replace("-", "")) if re.match(r"\d{4}-\d{2}-\d{2}", x["published_at"]) else 0)
        ))

        seen_titles = set()
        parsed_articles = 0
        artist_added = 0

        for art in candidates:
            t_key = norm_text(art["title"])[:20]
            if t_key in seen_titles:
                continue
            seen_titles.add(t_key)

            final_url = art["url"]
            extracted = []

            # 仅对直连的主流日音媒体正文进行排期提取（每个艺人最多精析 4 篇）
            host = urlparse(final_url).netloc.lower()
            if parsed_articles < 4 and any(dom in host for dom in PREFERRED_DOMAINS):
                parsed_articles += 1
                extracted, special_site = parse_article_events(final_url, name, art["title"], today_str)
                print(f"  [PARSE] {name} | {host} -> 提取 {len(extracted)} 场 | {art['title'][:36]}")
                if special_site:
                    final_url = special_site

                for ev in extracted:
                    key = (ev["artist"], ev["date"], ev["venue"])
                    if key not in existing_keys:
                        existing_events.append(ev)
                        existing_keys.add(key)
                        artist_added += 1
                        added_total += 1
                time.sleep(0.35)

            all_alerts.append({
                "artist": name,
                "title": art["title"],
                "source": art["source"],
                "published_at": art["published_at"],
                "url": final_url,
                "extracted_count": len(extracted),
            })

        print(f"[OK] {name}: 情报 {len(seen_titles)} 条，精析 {parsed_articles} 篇，自动写入新场次 {artist_added} 场")
        time.sleep(0.25)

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
            "color": a.get("color", "#4f46e5"),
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

import email.utils
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup
try:
    from googlenewsdecoder import gnewsdecoder as _decode_gnews
except ImportError:
    from googlenewsdecoder import new_decoderv1 as _decode_gnews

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

# 排除发专、抽票、电视播出等非演出日期行，防止误写入日历
NON_CONCERT_NOISE = (
    "発売", "リリース", "配信", "先行", "受付", "抽選", "当落", "申込",
    "締切", "放送", "オンエア", "上映", "公開", "予約", "販売開始", "一般発売"
)

# 优先抓正文解析的日本主流音乐媒体域名（排期排版最规范）
PREFERRED_DOMAINS = (
    "natalie.mu", "ototoy.jp", "mikiki.tokyo.jp", "barks.jp",
    "rockinon.com", "skream.jp", "spice.eplus.jp", "billboard-japan.com",
    "oricon.co.jp", "realsound.jp", "bezzy.jp", "thefirsttimes.jp"
)

# 过滤非官方巡演特设网站的社媒与媒体链接
IGNORE_LINK_DOMAINS = (
    "natalie.mu", "twitter.com", "x.com", "instagram.com", "facebook.com",
    "youtube.com", "youtu.be", "tiktok.com", "line.me", "open.spotify.com",
    "music.apple.com", "amazon.co.jp", "tower.jp", "hmv.co.jp", "google.com",
    "yahoo.co.jp", "oricon.co.jp", "ototoy.jp", "barks.jp", "mikiki.tokyo.jp",
)

# 按长度降序，优先匹配带“都/府/県”的全称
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
PREF_FULL_REGEX = re.compile(
    r"(?:" + "|".join(re.escape(full) for full, _ in PREF_LIST) + r"|"
    + "|".join(re.escape(short) + r"(?=[・\s/ ])" for short in PREF_SHORT) + r")"
)
PREF_TO_SHORT = {full: short for full, short in PREF_LIST}
for s in PREF_SHORT:
    PREF_TO_SHORT[s] = s

DATE_FULL_RE = re.compile(r"(202[6-9])\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})\s*日?")
DATE_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[月./]\s*(\d{1,2})\s*日?\s*[（(\[【][月火水木金土日祝]")
TIME_RE = re.compile(
    r"(?:開場|OPEN)\s*[:：]?\s*(\d{1,2}:\d{2}).{0,18}?(?:開演|START)\s*[:：]?\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
VENUE_KEYWORD_RE = re.compile(
    r"(?:ドーム|アリーナ|ホール|スタジアム|メッセ|会館|劇場|体育館|ガーデン|"
    r"Zepp|Billboard|QUATTRO|シアター|展示館|センター|きたえーる|ビッグハット|"
    r"ハレノワ|hitaru|サンパレス|歌劇座|グランシアタ|武道館|城ホール|ライブハウス|CLUB|UNIT|O-EAST|LOFT)",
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


def decode_gnews_url(url: str) -> str:
    """将 Google News RSS 的加密跳转链接解码为真实原文地址"""
    if "news.google.com" not in url:
        return url
    try:
        res = _decode_gnews(url, interval=0.5)
        if isinstance(res, dict) and (res.get("success") or res.get("status")) and res.get("decoded_url"):
            return res["decoded_url"]
    except Exception as exc:
        print(f"  [WARN] 解码 Google News URL 失败: {exc}")
    return url


def clean_venue_tail(text: str) -> str:
    """去掉场馆名后面附带的日媒按钮字样、开场时间、票价等后缀"""
    s = re.sub(r"^[\s ・/：:－\-]+", "", text).strip()
    cut_patterns = [
        r"この予定をカレンダーに登録する.*",
        r"(?:開場|OPEN|開演|START)\s*[:：]?\s*\d{1,2}:\d{2}.*",
        r"[※＊].*",
        r"(?:料金|チケット|前売|出演|ゲスト|詳細|問|INFO|登録).*",
        r"https?://.*",
    ]
    for pat in cut_patterns:
        s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()
    # 去掉多余括号说明，保留场馆主体
    s = re.sub(r"\s{2,}.*$", "", s).strip()
    return s.rstrip("・/、。-－ ")


def extract_special_site(soup: BeautifulSoup, fallback_url: str) -> str:
    for a in soup.select("article a[href^='http'], .NA_article_body a[href^='http'], main a[href^='http']"):
        href = (a.get("href") or "").strip()
        host = urlparse(href).netloc.lower()
        if not host or any(d in host for d in IGNORE_LINK_DOMAINS):
            continue
        txt = a.get_text(" ", strip=True).lower()
        if any(w in href.lower() or w in txt for w in ("tour", "live", "feature", "special", "特設", "公式", "schedule")):
            return href
    return fallback_url


def parse_article_events(article_url: str, artist_name: str, fallback_title: str, today_str: str) -> tuple[list[dict], str]:
    """打开真实日媒新闻正文，提取未来日本演出场次与巡演特设网址"""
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
            # 捕捉排期段落正上方的巡演标题（如 Fujii Kaze「Prema World Tour」追加公演）
            if len(line) <= 65 and any(k in line.lower() for k in ("tour", "ツアー", "live", "ライブ", "公演", "anniversary", "20th", "10th")):
                if not DATE_FULL_RE.search(line) and "。" not in line:
                    current_tour = line

            if any(noise in line for noise in NON_CONCERT_NOISE):
                continue

            # 1) 提取日期（优先完整年月日，其次兼容同一排期块里省略年份的“M月D日（曜）”）
            date_str = None
            after_date = ""
            dm = DATE_FULL_RE.search(line)
            if dm:
                y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                current_year = y
                date_str = valid_future_date(y, mo, d, today_str)
                after_date = line[dm.end():]
            else:
                md = DATE_MD_RE.search(line)
                if md:
                    mo, d = int(md.group(1)), int(md.group(2))
                    date_str = valid_future_date(current_year, mo, d, today_str)
                    after_date = line[md.end():]

            if not date_str:
                continue

            # 合并日期后半句 + 下一行（兼容“日期一行、场馆下一行”的排版）
            next_line = lines[i + 1] if i + 1 < len(lines) else ""
            if DATE_FULL_RE.search(next_line) or DATE_MD_RE.search(next_line):
                next_line = ""
            candidate = (after_date + " " + next_line).strip()
            if any(noise in candidate for noise in NON_CONCERT_NOISE):
                continue

            # 2) 提取日本都道府县与紧随其后的场馆名
            pm = PREF_FULL_REGEX.search(candidate)
            if not pm:
                continue

            region = PREF_TO_SHORT.get(pm.group(0), pm.group(0))
            venue_raw = candidate[pm.end():]
            venue = clean_venue_tail(venue_raw)

            # 过滤太短/太长或像普通新闻句子的误匹配
            if len(venue) < 2 or len(venue) > 42 or "。" in venue:
                continue
            if len(venue) > 22 and not VENUE_KEYWORD_RE.search(venue):
                continue

            # 3) 提取开场/开演时间（检查本行与随后两行）
            time_window = " ".join(lines[i:min(i + 3, len(lines))])
            tm = TIME_RE.search(time_window)
            time_str = f"開場 {tm.group(1)} / 開演 {tm.group(2)}" if tm else "详见特設サイト"

            key = (date_str, venue)
            if key in seen_local:
                continue
            seen_local.add(key)

            events.append({
                "artist": artist_name,
                "tour": current_tour,
                "date": date_str,
                "region": region,
                "venue": venue,
                "time": time_str,
                "url": special_site,
            })
    except Exception as exc:
        print(f"  [WARN] 解析正文失败 ({article_url}): {exc}")

    return events, special_site


def fetch_natalie_global_rss() -> list[dict]:
    """拉取音楽ナタリー官方最新 RSS（直连真实文章 URL，无需解码）"""
    url = "https://natalie.mu/music/feed/news"
    entries = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}

        # 兼容 RSS 2.0 与 Atom
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            desc = (item.findtext("description") or "").strip()
            if title and link:
                entries.append({"title": title, "link": link, "pub": pub, "desc": desc})

        for entry in root.findall(".//atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            pub = (entry.findtext("atom:updated", default="", namespaces=ns) or "").strip()
            desc = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
            if title and link:
                entries.append({"title": title, "link": link, "pub": pub, "desc": desc})
    except Exception as exc:
        print(f"[WARN] 拉取 Natalie 官方 RSS 失败: {exc}")
    return entries


def fetch_google_news_rss(query: str, limit: int = 8) -> list[dict]:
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
                "raw_url": link,
            })
    except Exception as exc:
        print(f"[WARN] Google News RSS 失败 ({query[:40]}): {exc}")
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

    # 通道 1：先拉一次音楽ナタリー官方最新 RSS
    natalie_feed = fetch_natalie_global_rss()
    print(f"[INFO] 音楽ナタリー官方 RSS 获取 {len(natalie_feed)} 条最新动态")

    all_alerts = []
    added_total = 0

    for item in artists_cfg:
        name = item["name"].strip()
        aliases = item.get("aliases") or []
        tokens = build_artist_match_tokens(name, aliases)
        norm_tokens = [norm_text(t) for t in tokens if len(norm_text(t)) >= 2]

        candidate_articles = []
        seen_urls = set()

        # 1) 匹配 Natalie 官方最新 RSS
        for entry in natalie_feed:
            hay = norm_text(entry["title"] + " " + entry["desc"])
            if any(nt in hay for nt in norm_tokens) and any(k in entry["title"].lower() for k in LIVE_KEYWORDS):
                if entry["link"] not in seen_urls:
                    seen_urls.add(entry["link"])
                    candidate_articles.append({
                        "title": entry["title"],
                        "source": "音楽ナタリー",
                        "published_at": entry["pub"][:10] if entry["pub"] else today_str,
                        "url": entry["link"],
                        "priority": 0,
                    })

        # 2) 用 Google News RSS 定向搜 Natalie + 综合日音媒体（解决新加艺人或历史官宣）
        query_names = tokens[:2]
        name_expr = " OR ".join(f'"{n}"' for n in query_names)

        gn_natalie = fetch_google_news_rss(
            f"site:natalie.mu/music/news ({name_expr}) (ツアー OR ライブ OR 公演 OR ドーム OR アリーナ)",
            limit=4,
        )
        gn_general = fetch_google_news_rss(
            f"({name_expr}) (ツアー OR ライブ OR ワンマン OR 追加公演) (2026 OR 2027 OR 2028)",
            limit=5,
        )

        # 按优先度排序：Natalie 最前，其他主流音乐媒体次之
        combined_gn = [(0, g) for g in gn_natalie] + [(1, g) for g in gn_general]
        parsed_count_for_artist = 0
        artist_added = 0

        # 合并所有候选文章并解码前 3 篇高优先级文章正文
        for prio, g in combined_gn:
            candidate_articles.append({
                "title": g["title"],
                "source": g["source"],
                "published_at": g["published_at"] or today_str,
                "url": g["raw_url"],
                "priority": prio,
            })

        # 按优先级 + 发布日期倒序
        candidate_articles.sort(key=lambda x: (x["priority"], -(int(x["published_at"].replace("-", "")) if re.match(r"\d{4}-\d{2}-\d{2}", x["published_at"]) else 0)))

        seen_norm_titles = set()
        for art in candidate_articles:
            t_key = norm_text(art["title"])[:22]
            if t_key in seen_norm_titles:
                continue
            seen_norm_titles.add(t_key)

            final_url = art["url"]
            extracted = []

            # 对每个艺人最多解码并深入解析 3 篇最相关的最新巡演通稿
            if parsed_count_for_artist < 3:
                if "news.google.com" in final_url:
                    final_url = decode_gnews_url(final_url)

                host = urlparse(final_url).netloc.lower()
                if any(dom in host for dom in PREFERRED_DOMAINS):
                    parsed_count_for_artist += 1
                    extracted, special_site = parse_article_events(final_url, name, art["title"], today_str)
                    if special_site:
                        final_url = special_site

                    for ev in extracted:
                        key = (ev["artist"], ev["date"], ev["venue"])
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
                "published_at": art["published_at"],
                "url": final_url,
                "extracted_count": len(extracted),
            })

        print(f"[OK] {name}: 收集情报 {len(seen_norm_titles)} 条，自动解析写入新场次 {artist_added} 场")
        time.sleep(0.3)

    # 情报去重并按发布日期倒序保留最新 60 条
    dedup_alerts = []
    seen_alert_keys = set()
    for al in sorted(all_alerts, key=lambda x: x.get("published_at", ""), reverse=True):
        key = (al["artist"], norm_text(al["title"])[:24])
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
if __name__ == "__main__":
    main()

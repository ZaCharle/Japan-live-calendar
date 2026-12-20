import email.utils
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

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
    "ツアー", "TOUR", "ライブ", "LIVE", "公演", "ワンマン",
    "ドーム", "アリーナ", "武道館", "スタジアム", "ホール", "フェス", "周年", "20th", "10th"
)

PREFECTURES = [
    "北海道", "青森", "岩手", "宮城", "秋田", "山形", "福島",
    "茨城", "栃木", "群馬", "埼玉", "千葉", "東京", "神奈川",
    "新潟", "富山", "石川", "福井", "山梨", "長野", "岐阜",
    "静岡", "愛知", "三重", "滋賀", "京都", "大阪", "兵庫",
    "奈良", "和歌山", "鳥取", "島根", "岡山", "広島", "山口",
    "徳島", "香川", "愛媛", "高知", "福岡", "佐賀", "長崎",
    "熊本", "大分", "宮崎", "鹿児島", "沖縄",
]

DATE_RE = re.compile(r"(202[6-9])\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})")
TIME_RE = re.compile(
    r"(?:開場|OPEN)\s*[:：]?\s*(\d{1,2}:\d{2}).{0,18}?(?:開演|START)\s*[:：]?\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
VENUE_RE = re.compile(
    r"([^\s、。・「」\[\]【】()（）]{2,28}?(?:ドーム|アリーナ|ホール|スタジアム|メッセ|会館|劇場|体育館|"
    r"ガーデン|Zepp[^\s、。]*|Billboard[^\s、。]*|QUATTRO|シアター|展示館|センター|きたえーる|"
    r"ビッグハット|ハレノワ|hitaru|サンパレス|歌劇座|グランシアタ|武道館|城ホール))",
    re.IGNORECASE,
)

# 过滤非巡演特设站的常见社交媒体/媒体域名
IGNORE_LINK_DOMAINS = (
    "natalie.mu", "twitter.com", "x.com", "instagram.com", "facebook.com",
    "youtube.com", "youtu.be", "tiktok.com", "line.me", "open.spotify.com",
    "music.apple.com", "amazon.co.jp", "tower.jp", "hmv.co.jp", "google.com",
)


def valid_future_date(y: int, m: int, d: int, today_str: str) -> str | None:
    try:
        dt = datetime(y, m, d)
    except ValueError:
        return None
    s = dt.strftime("%Y-%m-%d")
    if s < today_str or y > 2028:
        return None
    return s


def search_google_news_rss(artist_name: str, aliases: list[str]) -> list[dict]:
    """用艺人名自动检索日本区近期巡演/公演新闻（Google News RSS）"""
    query_names = [artist_name] + [a for a in aliases if a][:1]
    name_expr = " OR ".join(f'"{n}"' for n in query_names)
    q = f"({name_expr}) (ツアー OR ライブ OR ワンマン OR 公演) (2026 OR 2027 OR 2028)"
    url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=ja&gl=JP&ceid=JP:ja"

    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for item in root.findall("./channel/item")[:6]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = (source_el.text or "Google News JP").strip() if source_el is not None else "Google News JP"

            # 过滤明显不相关的娱乐八卦
            if not any(k.lower() in title.lower() for k in LIVE_KEYWORDS):
                continue

            pub_date = ""
            if pub_raw:
                try:
                    dt = email.utils.parsedate_to_datetime(pub_raw).astimezone(JST)
                    pub_date = dt.strftime("%Y-%m-%d")
                except Exception:
                    pub_date = ""

            # 去掉新闻标题尾部自带的 " - 媒体名"
            clean_title = re.sub(r"\s*[-–—]\s*[^-–—]{2,25}$", "", title).strip()
            items.append({
                "artist": artist_name,
                "title": clean_title or title,
                "source": source,
                "published_at": pub_date,
                "url": link,
                "extracted_count": 0,
            })
    except Exception as exc:
        print(f"[WARN] Google News RSS ({artist_name}): {exc}")
    return items


def search_natalie_and_parse(artist_name: str, aliases: list[str], today_str: str) -> tuple[list[dict], list[dict]]:
    """
    从音楽ナタリー检索该艺人的最新巡演通稿：
    1) 返回最新情报列表
    2) 打开最相关的前 2 篇巡演通稿，提取文中的官方特设网站与场次排期
    """
    search_term = aliases[0] if (aliases and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", aliases[0])) else artist_name
    search_url = f"https://natalie.mu/music/search?query={quote_plus(search_term + ' ツアー ライブ')}"

    alerts = []
    extracted_events = []

    try:
        resp = requests.get(search_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        article_links = []
        seen_urls = set()
        for a in soup.find_all("a", href=True):
            href = urljoin("https://natalie.mu", a["href"])
            if "/music/news/" not in href or href in seen_urls:
                continue
            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            if len(title) < 8:
                continue
            if not any(k.lower() in title.lower() for k in LIVE_KEYWORDS):
                continue
            seen_urls.add(href)
            article_links.append((title, href))
            if len(article_links) >= 4:
                break

        for idx, (title, art_url) in enumerate(article_links):
            event_count_in_article = 0
            pub_date = ""
            special_site = art_url

            # 仅深入抓取前 2 篇最新巡演通稿正文，兼顾准确度与运行速度
            if idx < 2:
                try:
                    time.sleep(0.6)
                    ar = requests.get(art_url, headers=HEADERS, timeout=15)
                    ar.raise_for_status()
                    asoup = BeautifulSoup(ar.text, "html.parser")

                    # 发布日期
                    t_el = asoup.find("time")
                    if t_el:
                        dm = DATE_RE.search(t_el.get_text(" ", strip=True))
                        if dm:
                            pub_date = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"

                    # 尝试提取文中附带的官方巡演特设网站链接
                    for ext_a in asoup.select("article a[href^='http'], .NA_article_body a[href^='http']"):
                        href = ext_a["href"].strip()
                        host = urlparse(href).netloc.lower()
                        if not host or any(d in host for d in IGNORE_LINK_DOMAINS):
                            continue
                        link_txt = ext_a.get_text(" ", strip=True).lower()
                        if any(w in href.lower() or w in link_txt for w in ("tour", "live", "feature", "special", "特設", "公式")):
                            special_site = href
                            break

                    # 按行解析通稿底部的“公演スケジュール”列表
                    body = asoup.select_one(".NA_article_body") or asoup.find("article") or asoup
                    lines = [ln.strip() for ln in body.get_text("\n").splitlines() if ln.strip()]

                    current_tour = title[:60]
                    for i, line in enumerate(lines):
                        dm = DATE_RE.search(line)
                        if not dm:
                            continue
                        date_str = valid_future_date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)), today_str)
                        if not date_str:
                            continue

                        # 合并当前行与紧邻下一行，兼容“日期一行、场馆下一行”的通稿排版
                        window = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
                        vm = VENUE_RE.search(window)
                        if not vm:
                            continue

                        venue = vm.group(1).strip()
                        region = next((p for p in PREFECTURES if p in window), "日本")
                        tm = TIME_RE.search(window)
                        time_str = f"開場 {tm.group(1)} / 開演 {tm.group(2)}" if tm else "详见特設サイト"

                        extracted_events.append({
                            "artist": artist_name,
                            "tour": current_tour,
                            "date": date_str,
                            "region": region,
                            "venue": venue,
                            "time": time_str,
                            "url": special_site,
                        })
                        event_count_in_article += 1
                except Exception as exc:
                    print(f"[WARN] 解析通稿失败 ({art_url}): {exc}")

            alerts.append({
                "artist": artist_name,
                "title": title,
                "source": "音楽ナタリー",
                "published_at": pub_date or today_str,
                "url": special_site if special_site != art_url else art_url,
                "article_url": art_url,
                "extracted_count": event_count_in_article,
            })
    except Exception as exc:
        print(f"[WARN] Natalie 搜索失败 ({artist_name}): {exc}")

    return alerts, extracted_events


def main():
    now_jst = datetime.now(JST)
    today_str = now_jst.strftime("%Y-%m-%d")

    if not ARTISTS_FILE.exists():
        raise FileNotFoundError("缺少 artists.json，请先创建艺人名单文件")

    artists_cfg = json.loads(ARTISTS_FILE.read_text(encoding="utf-8"))
    if DATA_FILE.exists():
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    else:
        data = {"updated_at": "", "artists": [], "events": [], "news_alerts": []}

    existing_events = data.get("events", [])
    existing_keys = {(e["artist"], e["date"], e["venue"]) for e in existing_events}

    all_alerts = []
    added_events = 0

    for item in artists_cfg:
        name = item["name"].strip()
        aliases = item.get("aliases") or []

        nat_alerts, nat_events = search_natalie_and_parse(name, aliases, today_str)
        gn_alerts = search_google_news_rss(name, aliases)

        for ev in nat_events:
            key = (ev["artist"], ev["date"], ev["venue"])
            if key not in existing_keys:
                existing_events.append(ev)
                existing_keys.add(key)
                added_events += 1

        all_alerts.extend(nat_alerts)
        all_alerts.extend(gn_alerts)
        print(f"[OK] {name}: 情报 {len(nat_alerts) + len(gn_alerts)} 条，自动解析新场次 {len(nat_events)} 场")
        time.sleep(0.5)

    # 情报去重并按发布日期倒序保留最新 45 条
    dedup_alerts = []
    seen_titles = set()
    for al in sorted(all_alerts, key=lambda x: x.get("published_at", ""), reverse=True):
        norm = re.sub(r"\s+", "", al["title"])[:26]
        key = (al["artist"], norm)
        if key in seen_titles:
            continue
        seen_titles.add(key)
        dedup_alerts.append(al)

    existing_events.sort(key=lambda x: (x["date"], x["artist"]))

    # 同步 artists 元数据（保留颜色和别名，不强制要求 url）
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
        "news_alerts": dedup_alerts[:45],
    }

    DATA_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"全部完成：本次自动新增 {added_events} 场演出，汇总 {len(output['news_alerts'])} 条新巡演情报。")


if __name__ == "__main__":
    main()

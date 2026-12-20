import hashlib
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

DATA_FILE = Path("concerts.json")
STATE_FILE = Path("scripts/page_hashes.json")
ALERT_FILE = Path("scripts/pending_alerts.md")
JST = timezone(timedelta(hours=9))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

DEFAULT_SOURCES = {
    "SAKANACTION": "https://sakanaction.jp/live_information/schedule/list/",
    "King Gnu": "https://kinggnu.jp/live/",
    "椎名林檎": "https://www.kronekodow.com/live/",
    "宇多田ヒカル": "https://www.utadahikaru.jp/live/",
    "ZUTOMAYO": "https://zutomayo.net/live/",
    "ONE OK ROCK": "https://www.oneokrock.com/jp/tour/",
    "米津玄師": "https://reissuerecords.net/live/",
    "toe": "https://www.toe.st/category/shows/",
    "Ado": "https://www.universal-music.co.jp/ado/news/",
    "RADWIMPS": "https://radwimps.jp/live/",
    "Suchmos": "https://www.suchmos.com/live/",
    "SPITZ": "https://spitz-web.com/live/",
    "Vaundy": "https://vaundy.jp/live_information/schedule/list/",
    "藤井 風": "https://fujiikaze.com/live/",
    "あいみょん": "https://www.aimyong.net/live_information/schedule/list/",
}

# 日本 47 都道府县简称词典，用于从文本块中定位演出地区
PREFECTURES = [
    "北海道", "青森", "岩手", "宮城", "秋田", "山形", "福島",
    "茨城", "栃木", "群馬", "埼玉", "千葉", "東京", "神奈川",
    "新潟", "富山", "石川", "福井", "山梨", "長野", "岐阜",
    "静岡", "愛知", "三重", "滋賀", "京都", "大阪", "兵庫",
    "奈良", "和歌山", "鳥取", "島根", "岡山", "広島", "山口",
    "徳島", "香川", "愛媛", "高知", "福岡", "佐賀", "長崎",
    "熊本", "大分", "宮崎", "鹿児島", "沖縄",
]

DATE_RE = re.compile(r"(202[6-9])\s*[./\-年]\s*(\d{1,2})\s*[./\-月]\s*(\d{1,2})")
TIME_RE = re.compile(
    r"(?:開場|OPEN)\s*[:：]?\s*(\d{1,2}:\d{2}).{0,15}?(?:開演|START)\s*[:：]?\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
VENUE_HINT_RE = re.compile(
    r"([^\s、。\[\]【】()（）]{2,28}?(?:ドーム|アリーナ|ホール|スタジアム|メッセ|会館|劇場|体育館|ガーデン|Zepp|Billboard|LIVE\s*HOUSE|CLUB|QUATTRO|シアター|展示館|センター|きたえーる|ビッグハット|ハレノワ|hitaru|サンパレス|歌劇座|グランシアタ))",
    re.IGNORECASE,
)


def parse_json_ld(soup: BeautifulSoup, artist: str, base_url: str, today_str: str) -> list:
    """第一层：优先提取网页内置的 Schema.org MusicEvent 结构化数据"""
    events = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            payload = json.loads(script.string or "")
        except Exception:
            continue
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("@type") not in ("MusicEvent", "Event"):
                continue
            start_raw = str(item.get("startDate", ""))
            m = re.match(r"(\d{4}-\d{2}-\d{2})", start_raw)
            if not m or m.group(1) < today_str:
                continue
            loc = item.get("location") or {}
            venue = loc.get("name", "") if isinstance(loc, dict) else ""
            addr = loc.get("address", "") if isinstance(loc, dict) else ""
            region = next((p for p in PREFECTURES if p in str(addr) or p in venue), "日本")
            if not venue:
                continue
            events.append({
                "artist": artist,
                "tour": item.get("name") or f"{artist} Live",
                "date": m.group(1),
                "region": region,
                "venue": venue.strip(),
                "time": "详见特設サイト",
                "url": urljoin(base_url, item.get("url") or base_url),
            })
    return events


def parse_by_rules(soup: BeautifulSoup, artist: str, base_url: str, today_str: str) -> list:
    """第二层：基于常见列表项块 + 日期/场馆/时间正则提取"""
    events = []
    seen_local = set()

    # 按常见演出条目容器切块，避免整页跨条错配
    blocks = soup.find_all(["li", "article", "tr", "div"])
    for block in blocks:
        # 跳过过大的外层容器
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if len(text) < 12 or len(text) > 360:
            continue

        dm = DATE_RE.search(text)
        if not dm:
            continue
        y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            continue
        date_str = f"{y:04d}-{mo:02d}-{d:02d}"
        if date_str < today_str:
            continue

        vm = VENUE_HINT_RE.search(text)
        if not vm:
            continue
        venue = vm.group(1).strip()

        region = next((p for p in PREFECTURES if p in text), "日本")
        tm = TIME_RE.search(text)
        time_str = f"開場 {tm.group(1)} / 開演 {tm.group(2)}" if tm else "详见特設サイト"

        # 尽量提取该条目对应的详情/特设链接
        link_tag = block.find("a", href=True)
        link = urljoin(base_url, link_tag["href"]) if link_tag else base_url

        # 粗提巡演名（取日期和场馆之外较长的标题片段，或取页面 <title>）
        title_tag = block.find(["h2", "h3", "h4", "strong"])
        tour_name = title_tag.get_text(" ", strip=True) if title_tag else f"{artist} Live"
        if len(tour_name) > 80:
            tour_name = tour_name[:80]

        key = (date_str, venue)
        if key in seen_local:
            continue
        seen_local.add(key)

        events.append({
            "artist": artist,
            "tour": tour_name,
            "date": date_str,
            "region": region,
            "venue": venue,
            "time": time_str,
            "url": link,
        })
    return events


# 如需为某个结构特殊的官网写专属选择器，可在此注册函数：func(soup, base_url, today_str) -> list
CUSTOM_PARSERS = {
    # "SAKANACTION": parse_sakanaction_custom,
}


def clean_page_hash(soup: BeautifulSoup) -> str:
    """去除脚本、样式和动态随机数后计算正文哈希，用于变动检测"""
    clone = BeautifulSoup(str(soup), "html.parser")
    for tag in clone(["script", "style", "noscript", "svg", "footer", "nav"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", clone.get_text(" ", strip=True))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def main():
    now_jst = datetime.now(JST)
    today_str = now_jst.strftime("%Y-%m-%d")

    data = json.loads(DATA_FILE.read_text(encoding="utf-8")) if DATA_FILE.exists() else {
        "updated_at": "", "artists": [], "events": []
    }
    prev_hashes = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    new_hashes = dict(prev_hashes)

    existing_keys = {(e["artist"], e["date"], e["venue"]) for e in data.get("events", [])}

    sources = dict(DEFAULT_SOURCES)
    for a in data.get("artists", []):
        if a.get("name") and a.get("url"):
            sources.setdefault(a["name"], a["url"])

    added_total = 0
    alerts = []

    for artist, url in sources.items():
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")

            page_hash = clean_page_hash(soup)
            changed = prev_hashes.get(artist) and prev_hashes.get(artist) != page_hash
            new_hashes[artist] = page_hash

            if artist in CUSTOM_PARSERS:
                extracted = CUSTOM_PARSERS[artist](soup, url, today_str)
            else:
                extracted = parse_json_ld(soup, artist, url, today_str)
                if not extracted:
                    extracted = parse_by_rules(soup, artist, url, today_str)

            added_artist = 0
            for ev in extracted:
                key = (artist, ev["date"], ev["venue"])
                if key not in existing_keys:
                    data["events"].append(ev)
                    existing_keys.add(key)
                    added_artist += 1
                    added_total += 1

            # 兜底机制：页面变了但规则没抽到新场次，写入提醒清单（如海报官宣、结构改版）
            if changed and added_artist == 0:
                alerts.append(f"- **{artist}** 官网 Live 页有内容变动，但规则未自动提取到新场次，建议查看：{url}")

            print(f"[OK] {artist}: 识别 {len(extracted)} 条，新增 {added_artist} 条")
        except Exception as exc:
            print(f"[WARN] {artist} 抓取失败: {exc}")

    data["events"].sort(key=lambda x: (x["date"], x["artist"]))
    data["updated_at"] = now_jst.strftime("%Y-%m-%d %H:%M JST")
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(new_hashes, ensure_ascii=False, indent=2), encoding="utf-8")

    if alerts:
        ALERT_FILE.write_text(
            f"# 官网变动人工复核清单 ({data['updated_at']})\n\n" + "\n".join(alerts) + "\n",
            encoding="utf-8",
        )
        print(f"有 {len(alerts)} 个艺人页面存在未解析变动，已记录至 {ALERT_FILE}")
    elif ALERT_FILE.exists():
        ALERT_FILE.unlink()

    print(f"更新完毕：本次新增 {added_total} 场，总计 {len(data['events'])} 场。")


if __name__ == "__main__":
    main()
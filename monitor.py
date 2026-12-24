#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

CHANNEL_URL = "https://t.me/s/nonjupasspreadsheet"
STATE_FILE = Path(__file__).resolve().parent / "seen_posts.json"

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

RULES = [
    {"name": "CityU 1030A (GOM)", "groups": [["1030a"]]},
    {"name": "CityU 1030A (GOM)", "groups": [["cityu", "城大"], ["global operations", "環球營運", "gom"]]},
    {"name": "CityU 1276A (PAG)", "groups": [["1276a"]]},
    {"name": "CityU 1276A (PAG)", "groups": [["cityu", "城大"], ["public affairs", "公共事務", "pag"]]},
    {
        "name": "HKBU BBA",
        "groups": [
            ["hkbu", "浸大", "baptist"],
            ["bba", "ai for business", "retail", "零售", "marketing", "市場", "isbi", "business", "商科"],
        ],
    },
    {"name": "HKMU", "groups": [["hkmu", "都大", "metropolitan"]]},
    {"name": "HSUHK", "groups": [["hsuhk", "hsu", "恒大", "恆大", "hang seng"]]},
]


class TelegramWebParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.posts = []
        self.current_post_id = None
        self.in_text = False
        self.div_depth = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag == "div":
            if "data-post" in attr_dict:
                self.current_post_id = attr_dict["data-post"]
            classes = attr_dict.get("class", "").split()
            if "tgme_widget_message_text" in classes and not self.in_text:
                self.in_text = True
                self.div_depth = 1
                self.chunks = []
            elif self.in_text:
                self.div_depth += 1
        elif tag == "br" and self.in_text:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self.in_text:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if tag == "div" and self.in_text:
            self.div_depth -= 1
            if self.div_depth == 0:
                self.in_text = False
                if self.current_post_id:
                    text = "".join(self.chunks).strip()
                    if text:
                        self.posts.append((self.current_post_id, text))


def fetch_posts():
    result = subprocess.run(
        [
            "curl",
            "-sL",
            "--max-time",
            "25",
            "-A",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
            CHANNEL_URL,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    parser = TelegramWebParser()
    parser.feed(result.stdout)
    return parser.posts


def keyword_in_text(kw: str, text_lower: str) -> bool:
    kw = kw.lower()
    if kw.isascii() and len(kw) <= 4 and kw.isalnum():
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None
    return kw in text_lower


def match_rules(text: str):
    text_lower = text.lower()
    matched = []
    for rule in RULES:
        if all(any(keyword_in_text(kw, text_lower) for kw in group) for group in rule["groups"]):
            if rule["name"] not in matched:
                matched.append(rule["name"])
    return matched


def send_ntfy(title: str, message: str, link: str = ""):
    if not NTFY_TOPIC:
        return
    body = message.strip()
    if len(body) > 1000:
        body = body[:997] + "..."
    payload = {
        "topic": NTFY_TOPIC,
        "title": title,
        "message": body,
        "priority": 4,
    }
    if link:
        payload["click"] = link

    res = subprocess.run(
        [
            "curl",
            "-sS",
            "--max-time",
            "15",
            "-X",
            "POST",
            "-H",
            "Content-Type: application/json",
            "--data-binary",
            "@-",
            "https://ntfy.sh",
        ],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
    )
    if res.returncode != 0:
        print(f"ntfy 推送失敗：{res.stderr.decode('utf-8', errors='ignore').strip()}")


def send_telegram(title: str, message: str, link: str = ""):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return
    full_text = f"【{title}】\n\n{message.strip()}"
    if link:
        full_text += f"\n\n帖文連結：{link}"
    if len(full_text) > 3800:
        full_text = full_text[:3797] + "..."

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": full_text}
    res = subprocess.run(
        [
            "curl",
            "-sS",
            "--max-time",
            "15",
            "-X",
            "POST",
            "-H",
            "Content-Type: application/json",
            "--data-binary",
            "@-",
            url,
        ],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
    )
    if res.returncode != 0:
        print(f"Telegram 推送失敗：{res.stderr.decode('utf-8', errors='ignore').strip()}")
    else:
        try:
            resp = json.loads(res.stdout.decode("utf-8"))
            if not resp.get("ok"):
                print(f"Telegram API 回報錯誤：{resp.get('description')}")
        except Exception:
            pass


def dispatch_alerts(subtitle: str, text: str, link: str = ""):
    if not NTFY_TOPIC and not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("警告：尚未偵測到 NTFY_TOPIC 或 TELEGRAM Secret，已略過手機推送。")
        return
    send_ntfy(f"Non-JUPAS｜{subtitle}", text, link)
    send_telegram(f"Non-JUPAS｜{subtitle}", text, link)


def post_sort_key(pid: str):
    parts = pid.rsplit("/", 1)
    return int(parts[-1]) if len(parts) == 2 and parts[-1].isdigit() else 0


def load_seen():
    if STATE_FILE.exists():
        try:
            return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            return set()
    return None


def save_seen(seen_ids):
    trimmed = sorted(seen_ids, key=post_sort_key)[-500:]
    STATE_FILE.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")


def check_once():
    posts = fetch_posts()
    if not posts:
        print("本次未能抓取到任何帖文（可能暫時連線異常），下次再重試。")
        return

    seen = load_seen()
    if seen is None:
        all_ids = {pid for pid, _ in posts}
        save_seen(all_ids)
        msg = f"GitHub 雲端監控已啟動，已建立 {len(all_ids)} 則現有帖文基準，之後出現目標新帖文會自動推送。"
        dispatch_alerts("雲端初始化完成", msg, CHANNEL_URL)
        print(msg)
        return

    new_matches = 0
    for pid, text in posts:
        if pid in seen:
            continue
        seen.add(pid)
        labels = match_rules(text)
        if labels:
            new_matches += 1
            subtitle = " / ".join(labels)
            link = f"https://t.me/{pid}"
            dispatch_alerts(subtitle, text, link)
            print(f"命中 [{subtitle}] -> {link}")

    save_seen(seen)
    if new_matches == 0:
        print(f"[{datetime.utcnow().strftime('%H:%M:%S')} UTC] 檢查完成，暫無目標新帖文。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="發送測試推送")
    args = parser.parse_args()

    if args.test:
        dispatch_alerts("雲端測試通知", "手機已成功連上 GitHub Actions 監控，關機也能正常收訊。", CHANNEL_URL)
        print("已發送測試通知。")
        return

    check_once()


if __name__ == "__main__":
    main()

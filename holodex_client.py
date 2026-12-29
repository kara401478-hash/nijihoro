"""
Holodex API (https://docs.holodex.net/) の薄いラッパー。
にじさんじ・ホロライブなど VTuber の配信中/配信予定情報を取得する。

APIキーは無料で発行できる:
  1. https://holodex.net/ にログイン
  2. 右上アカウントアイコン → Account Settings → API Key
"""
import os
from datetime import datetime, timedelta, timezone

import requests

BASE_URL = "https://holodex.net/api/v2"

# 画面/フィルタに表示する箱の名前(表示用の名称)。
# ぶいすぽ(VSPO)はHolodex側で正式なorg対応が確認できなかったため対象外にしています。
ORGS = ["Nijisanji", "Hololive"]

ORG_API_CANDIDATES: dict[str, list[str]] = {
    "Nijisanji": ["Nijisanji"],
    "Hololive": ["Hololive"],
}

# 複数orgにまたがって出てくるチャンネルのうち、確認の結果「正規のコラボ/
# 問題ない」と分かったチャンネル名(小文字)。ここに追記すると、
# app.pyでの非表示・notifier.pyでのアラート対象から外れる。
ALLOWED_CROSS_ORG_CHANNELS: list[str] = [
    "空星きらめ/sorahoshi kirame【にじさんじ】",
]


def is_allowed_cross_org(channel_name: str) -> bool:
    return channel_name.lower() in ALLOWED_CROSS_ORG_CHANNELS


def _get_api_key() -> str | None:
    return os.environ.get("HOLODEX_API_KEY")


def _headers() -> dict:
    key = _get_api_key()
    headers = {"user-agent": "vtuber-live-tracker/1.0"}
    if key:
        headers["X-APIKEY"] = key
    return headers


def _resolve_org(item: dict, query_org: str) -> str:
    """
    クエリに使ったorg(query側の都合)ではなく、そのチャンネル自身が持っている
    本来のorgフィールドを優先する。Holodexは検索クエリの都合で本来と違うorgの
    結果にチャンネルが紛れ込むことがあるため、channel.org の方が信頼できる。
    """
    channel_true_org = (item.get("channel", {}) or {}).get("org")
    if not channel_true_org:
        return query_org
    # 表記ゆれ(大文字小文字・空白)を吸収して正規のorg名に揃える
    canon = {o.lower(): o for o in ORGS}
    return canon.get(str(channel_true_org).strip().lower(), channel_true_org)


def _fetch_for_org_candidate(org_param: str, limit: int) -> list[dict]:
    params = {
        "org": org_param,
        "status": "live,upcoming",
        "limit": limit,
        "sort": "start_scheduled",
    }
    resp = requests.get(
        f"{BASE_URL}/live", params=params, headers=_headers(), timeout=15
    )
    resp.raise_for_status()
    return resp.json()


def fetch_live_and_upcoming(orgs: list[str], limit: int = 50) -> list[dict]:
    """
    指定した org (表示名, 複数可) の「配信中 + 配信予定」動画一覧を取得する。
    (取得失敗を検知したい場合は fetch_live_and_upcoming_with_status を使う)
    """
    videos, _failed = fetch_live_and_upcoming_with_status(orgs, limit=limit)
    return videos


def fetch_live_and_upcoming_with_status(
    orgs: list[str], limit: int = 50
) -> tuple[list[dict], list[str]]:
    """
    fetch_live_and_upcoming と同じだが、取得に失敗したorg名のリストも返す。
    (通信エラー等で全候補が失敗した場合のみ「失敗」として扱う。
     単に配信が0件だったケースは失敗として扱わない)

    戻り値: (動画リスト, 失敗したorg名のリスト)

    各動画要素(抜粋):
      - id: YouTube動画ID
      - title: タイトル
      - status: "live" | "upcoming"
      - start_scheduled / start_actual: 開始時刻
      - channel: {name, id, photo, ...}
      - _org: 表示用の箱名(チャンネル自身のorgフィールドを優先。無ければ検索クエリのorg)
    """
    results: list[dict] = []
    failed_orgs: list[str] = []
    for org in orgs:
        candidates = ORG_API_CANDIDATES.get(org, [org])
        org_data: list[dict] = []
        last_error: Exception | None = None
        got_success_response = False
        for candidate in candidates:
            try:
                data = _fetch_for_org_candidate(candidate, limit)
                got_success_response = True
            except requests.RequestException as e:
                last_error = e
                print(f"[holodex_client] {org}({candidate}) の取得に失敗: {e}")
                continue
            if data:
                org_data = data
                break  # ヒットしたらそれ以上候補を試さない
        if not got_success_response and last_error is not None:
            failed_orgs.append(org)
        for item in org_data:
            item["_org"] = _resolve_org(item, org)
        results.extend(org_data)
    return results, failed_orgs


def fetch_currently_live(orgs: list[str], limit: int = 50) -> list[dict]:
    """live中のものだけに絞って取得(通知botで使う)"""
    all_items = fetch_live_and_upcoming(orgs, limit=limit)
    return [v for v in all_items if v.get("status") == "live"]


def dedupe_videos(items: list[dict]) -> list[dict]:
    """
    複数org検索で同じ動画IDが重複した場合に1枚へ統合する。
    正規のコラボではなく、Holodex側のチャンネル分類ミスで同じチャンネルが
    複数orgにまたがって出てくるケースがほとんどのため、統合後の _org に
    "/" が含まれるものは分類ミスの疑いがあるサインとして扱える。
    """
    merged: dict[str, dict] = {}
    for v in items:
        vid = v.get("id")
        if not vid:
            continue
        if vid not in merged:
            merged[vid] = dict(v)
        else:
            existing_orgs = merged[vid]["_org"].split("/")
            this_org = v.get("_org", "")
            if this_org and this_org not in existing_orgs:
                merged[vid]["_org"] = "/".join(existing_orgs + [this_org])
    return list(merged.values())


PAGE_SIZE = 50
MAX_PAGES = 80  # 取りすぎ防止(1回の検索で最大4000件)


def fetch_past_with_status(
    orgs: list[str], days: int = 3, channel_id: str | None = None
) -> tuple[list[dict], list[str]]:
    """
    直近 days 日分の終了した配信を取得する。

    戻り値: (動画リスト, 取得に失敗したorg名のリスト)
    途中のページで失敗した場合は、取得できた分を返しつつ失敗扱いにする。
    """
    since = datetime.now(timezone.utc) - timedelta(days=days)
    results: list[dict] = []
    failed_orgs: list[str] = []
    # channel_id 指定時はそのライバーだけを1回検索する
    targets = [None] if channel_id else orgs
    for org in targets:
        params = {
            **({"channel_id": channel_id} if channel_id else {"org": org}),
            "status": "past",
            "type": "stream",
            "from": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sort": "available_at",
            "order": "desc",
            "limit": PAGE_SIZE,
        }
        for page in range(MAX_PAGES):
            params["offset"] = page * PAGE_SIZE
            try:
                resp = requests.get(
                    f"{BASE_URL}/videos", params=params, headers=_headers(), timeout=15
                )
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as e:
                print(f"[holodex_client] {org} の過去配信の取得に失敗: {e}")
                failed_orgs.append(org or "指定ライバー")
                break
            for item in data:
                item["_org"] = _resolve_org(item, org or "")
            results.extend(data)
            if len(data) < PAGE_SIZE:
                break
        else:
            print(f"[holodex_client] {org} の過去配信が上限に達したため打ち切り")
    return results, failed_orgs


def fetch_channels_with_status(orgs: list[str]) -> tuple[list[dict], list[str]]:
    """org に所属するライバーのチャンネル一覧を取得する(選択肢用)。"""
    results: list[dict] = []
    failed_orgs: list[str] = []
    for org in orgs:
        for page in range(20):
            params = {
                "type": "vtuber",
                "org": org,
                "limit": PAGE_SIZE,
                "offset": page * PAGE_SIZE,
            }
            try:
                resp = requests.get(
                    f"{BASE_URL}/channels", params=params, headers=_headers(), timeout=15
                )
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as e:
                print(f"[holodex_client] {org} のチャンネル一覧の取得に失敗: {e}")
                failed_orgs.append(org)
                break
            results.extend(data)
            if len(data) < PAGE_SIZE:
                break
    return results, failed_orgs

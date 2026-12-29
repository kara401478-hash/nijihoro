"""
にじさんじ・ホロライブ 配信一覧ビューア

実行方法:
  export HOLODEX_API_KEY=xxxxx   # https://holodex.net/ で無料発行
  streamlit run app.py
"""
import html
import importlib
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import streamlit as st

import holodex_client

# 更新後に古いモジュールが残ると ImportError になるため、毎回読み込み直す
importlib.reload(holodex_client)

from holodex_client import (
    ORGS,
    dedupe_videos,
    _get_api_key,
    fetch_live_and_upcoming_with_status,
    fetch_past_with_status,
    fetch_channels_with_status,
    is_allowed_cross_org,
)

st.set_page_config(page_title="配信ウォッチャー", page_icon="🔴", layout="wide")

# --- 季節テーマ(月に応じてバナーのグラデーションと絵文字を切り替え) ---
SEASON_THEMES = {
    "summer": {
        "grad": "linear-gradient(135deg,#00c6ff 0%,#0072ff 55%,#00b4d8 100%)",
        "bg": "linear-gradient(180deg,#d6f3ff 0%,#eefcff 260px,#ffffff 520px)",
        "emoji": "🌊☀️🍧",
        "label": "夏",
    },
    "autumn": {
        "grad": "linear-gradient(135deg,#f6d365 0%,#fda085 100%)",
        "bg": "linear-gradient(180deg,#fff2d9 0%,#fff8ec 260px,#ffffff 520px)",
        "emoji": "🍁🎑",
        "label": "秋",
    },
    "winter": {
        "grad": "linear-gradient(135deg,#5b86e5 0%,#36d1dc 100%)",
        "bg": "linear-gradient(180deg,#eaf6ff 0%,#f3fbff 260px,#ffffff 520px)",
        "emoji": "❄️⛄",
        "label": "冬",
    },
    "spring": {
        "grad": "linear-gradient(135deg,#ff9a9e 0%,#fecfef 100%)",
        "bg": "linear-gradient(180deg,#ffe9f0 0%,#fff3f7 260px,#ffffff 520px)",
        "emoji": "🌸🌷",
        "label": "春",
    },
}


def get_season() -> str:
    m = date.today().month
    if m in (6, 7, 8):
        return "summer"
    if m in (9, 10, 11):
        return "autumn"
    if m in (12, 1, 2):
        return "winter"
    return "spring"


THEME = SEASON_THEMES[get_season()]

st.markdown(
    """
    <style>
    /* NOTE: GithubIcon(Share/Fork等のツールバー)はStreamlit Community Cloud側が
       外側から被せているUIのため、アプリ内のCSSからは非表示にできません(仕様上の制約)。 */

    .vtube-banner {
        border-radius: 18px;
        padding: 18px 22px 22px 22px;
        margin-bottom: 18px;
        box-shadow: 0 4px 16px rgba(0,0,0,0.18);
    }
    .vtube-banner-title {
        font-size: 1.6rem; font-weight: 800; color: #ffffff;
        text-shadow: 0 1px 3px rgba(0,0,0,0.25);
        margin: 0;
    }
    .vtube-banner-sub {
        font-size: 0.85rem; color: rgba(255,255,255,0.9);
        margin-top: 4px;
    }

    .vtube-card {
        border: 1px solid #ddd;
        border-radius: 10px;
        overflow: hidden;
        height: 250px;
        display: flex;
        flex-direction: column;
        margin-bottom: 14px;
        background: #ffffff;
        box-shadow: 0 2px 6px rgba(0,0,0,0.08);
    }
    .vtube-thumb { width: 100%; height: 110px; object-fit: cover; }
    .vtube-body { padding: 8px 10px; flex: 1; overflow: hidden; }
    .vtube-org { font-size: 11px; color: #0072ff; margin-bottom: 2px; font-weight: 600; }
    .vtube-channel-row {
        display: flex; align-items: center; gap: 6px; margin-bottom: 6px;
    }
    .vtube-avatar {
        width: 20px; height: 20px; border-radius: 50%;
        object-fit: cover; flex-shrink: 0;
    }
    .vtube-name {
        font-size: 13px; font-weight: bold; white-space: nowrap;
        overflow: hidden; text-overflow: ellipsis; color: #111;
    }
    .vtube-title {
        font-size: 12.5px; line-height: 1.4; display: -webkit-box;
        -webkit-line-clamp: 3; -webkit-box-orient: vertical;
        overflow: hidden; text-decoration: none; color: #333;
    }

    /* --- モバイル最適化(幅640px以下) --- */
    @media (max-width: 640px) {
        .block-container {
            padding-left: 0.7rem !important;
            padding-right: 0.7rem !important;
            padding-top: 1.2rem !important;
        }
        .vtube-banner { padding: 14px 16px 18px 16px; border-radius: 14px; }
        .vtube-banner-title { font-size: 1.15rem !important; line-height: 1.3 !important; }
        .vtube-banner-sub { font-size: 0.75rem !important; }
        h3 { font-size: 1.05rem !important; }
        .vtube-card { height: 210px; }
        .vtube-thumb { height: 85px; }
        .vtube-name { font-size: 12px; }
        .vtube-title { font-size: 11.5px; -webkit-line-clamp: 2; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    f"""
    <style>
    [data-testid="stAppViewContainer"], .stApp {{
        background: {THEME['bg']};
        background-attachment: fixed;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

WEEKDAY_JP = ["月", "火", "水", "木", "金", "土", "日"]

# 日本時間はDSTが無いので固定オフセットでOK(サーバーのタイムゾーンに依存しない)
JST = timezone(timedelta(hours=9))


def parse_start(v: dict):
    raw = v.get("start_actual") or v.get("start_scheduled")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(JST)
    except ValueError:
        return None


def parse_available(v: dict):
    """開始時刻が無い過去動画向けのフォールバック。"""
    raw = v.get("available_at")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(JST)
    except ValueError:
        return None


def format_date_header(d) -> str:
    return f"{d.month}月{d.day}日({WEEKDAY_JP[d.weekday()]})"


# ホロスターズ(ホロライブの男性ブランド)のメンバー名。
# JP勢はチャンネル名に"HOLOSTARS"の文字列が入らない命名規則(例: "Roberu Ch. 夕刻ロベル")
# のため、org/名前だけでは自動判定できず、メンバー名を直接リストして除外している。
# 新メンバー debut時はここに追記が必要。
HOLOSTARS_NAMES = [
    # JP (現役)
    "夕刻ロベル", "荒咬オウガ", "影山シエン", "アステル・レダ", "アルランディス",
    "夜十神封魔", "羽継烏有", "水無世燐央", "奏手イヅル", "花咲みやび", "律可", "岸堂天真",
    # EN (TEMPUS / ARMIS)
    "Regis Altare", "Axel Syrios", "Gavis Bettel", "Machina X Flayon",
    "Banzoin Hakka", "Josuiji Shinri", "Jurard T Rexford", "Goldbullet",
    "Octavio", "Crimzon Ruze",
    # 卒業/活動終了(念のため)
    "鏡見キラ", "月下カオル", "薬師寺朱雀", "緋崎ガンマ", "Magni Dezmond", "Noir Vesper",
    # HOLOSTARSの文字列が入るチャンネル名(EN勢の一部はこちらでも拾える)
    "holostars",
]


def is_holostars(channel_name: str) -> bool:
    name_lower = channel_name.lower()
    return any(marker.lower() in name_lower for marker in HOLOSTARS_NAMES)


def is_overseas_channel(channel: dict) -> bool:
    """EN(英語圏)・ID(インドネシア)などの海外勢を判定する。
    チャンネル名の表記だけでは当てにならない場合があるため、
    Holodexの suborg フィールド(存在する場合)も合わせて見る。"""
    name_lower = channel.get("name", "").lower()
    suborg_lower = (channel.get("suborg") or "").lower()
    name_markers = ["nijisanji en", "hololive-en", "hololive-id", "nijisanji id"]
    suborg_markers = ["english", "indonesia"]
    return any(m in name_lower for m in name_markers) or any(
        m in suborg_lower for m in suborg_markers
    )


# Holodex側の分類ミスで、にじさんじ/ホロライブと無関係なチャンネルが
# 稀に紛れ込むことがあるため、判明したものは手動で除外する。
MANUALLY_EXCLUDED_CHANNEL_NAMES = [
    "monsterz mate",
]


st.markdown(
    f"""
    <div class="vtube-banner" style="background:{THEME['grad']};">
      <p class="vtube-banner-title">🔴 にじさんじ / ホロライブ 配信ウォッチャー {THEME['emoji']}</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# --- お気に入り ---
# 値はチャンネル名に含まれる文字(空白は無視・大文字小文字は区別しない)。
# 先頭が "^" のものは「名前の先頭が一致」(短い名前の誤ヒット防止)。
MEMBERS = {
    "葛葉": ["葛葉", "kuzuha"],
    "叶": ["^叶", "^kanae"],
    "宝鐘マリン": ["宝鐘マリン", "houshoumarine"],
    "雪花ラミィ": ["雪花ラミィ", "yukihanalamy"],
    "博衣こより": ["博衣こより", "hakuikoyori"],
    "白銀ノエル": ["白銀ノエル", "shiroganenoel"],
    "加賀美ハヤト": ["加賀美ハヤト", "hayatokagami", "kagamihayato"],
    "早乙女ベリー": ["早乙女ベリー", "saotomeberry", "saotomeberyl"],
    "十河ののは": ["十河ののは", "sogawanonoha", "togawanonoha"],
    "鈴原るる": ["鈴原るる", "suzuharalulu"],
    "渚トラウト": ["渚トラウト", "nagisatrout"],
}
# ユニットは「公式チャンネル + メンバー全員」を表示する
UNITS = {
    "クロノワール": ["chronoir", "くろのわーる", "葛葉", "kuzuha", "^叶", "^kanae"],
    "ろふまお": [
        "rof-mao", "rofmao", "ろふまお", "剣持刀也", "kenmochitoya", "不破湊",
        "fuwaminato", "甲斐田晴", "kaidaharu", *MEMBERS["加賀美ハヤト"],
    ],
}
FAVORITES = {**MEMBERS, **UNITS}


def is_favorite(channel: dict, favorite: str) -> bool:
    names = [
        "".join((channel.get(k) or "").split()).lower()
        for k in ("name", "english_name")
    ]
    for marker in FAVORITES[favorite]:
        head = marker.startswith("^")
        marker = marker.lstrip("^").lower()
        if any(n.startswith(marker) if head else marker in n for n in names):
            return True
    return False


# --- サイドバー: フィルタ ---
with st.sidebar:
    st.header("フィルタ")
    selected_orgs = st.multiselect("箱を選択", ORGS, default=ORGS)
    favorite = st.selectbox(
        "お気に入りから選ぶ", [None, *FAVORITES],
        format_func=lambda f: f or "指定なし",
    )
    keyword = st.text_input(
        "推し検索(チャンネル名の一部)", "", disabled=bool(favorite)
    )
    if favorite:
        keyword = ""
    status_filter = st.radio("表示状態", ["すべて", "配信中のみ", "配信予定のみ", "過去の配信"], index=0)
    is_past = status_filter == "過去の配信"
    if is_past:
        # ライバーの選択肢と期間は、下の定義後に描画する
        past_box = st.container()
        title_keyword = st.text_input("タイトル検索(例: マイクラ、歌枠)", "")
    show_en = st.checkbox("海外勢(EN/ID)も表示する", value=True)
    refresh = st.button("🔄 最新の情報に更新")

if not selected_orgs:
    st.warning("左のサイドバーで箱を1つ以上選んでください。")
    st.stop()


@st.cache_data(ttl=60)
def load_videos(orgs):
    return fetch_live_and_upcoming_with_status(list(orgs))


@st.cache_data(ttl=600)
def load_past_videos(orgs, days, channel_id=None):
    return fetch_past_with_status(list(orgs), days=days, channel_id=channel_id)


@st.cache_data(ttl=86400)
def load_channels(orgs):
    return fetch_channels_with_status(list(orgs))


if refresh:
    load_videos.clear()
    load_past_videos.clear()
    load_channels.clear()

if is_past:
    channels, channel_failed = load_channels(tuple(selected_orgs))
    names = {
        c["id"]: c.get("name", c["id"])
        for c in channels
        if not is_holostars(c.get("name", ""))
        and (show_en or not is_overseas_channel(c))
        and keyword.lower() in c.get("name", "").lower()
    }
    with past_box:
        if channel_failed:
            st.caption("⚠️ ライバー一覧の一部が取得できませんでした")
        if favorite:
            channel_ids = [c["id"] for c in channels if is_favorite(c, favorite)]
        else:
            channel_id = st.selectbox(
                "ライバー指定(1人選ぶと1ヶ月まで表示)",
                [None] + sorted(names, key=names.get),
                format_func=lambda i: names.get(i, "全員"),
            )
            channel_ids = [channel_id] if channel_id else []
        labels = {1: "24時間", 2: "48時間", 3: "3日", 7: "1週間"}
        if channel_ids:
            labels[30] = "1ヶ月"
        past_days = st.radio(
            "期間", list(labels), index=2, horizontal=True, format_func=labels.get
        )
    if favorite and not channel_ids:
        st.warning(f"「{favorite}」のチャンネルが見つかりませんでした。箱の選択を確認してください。")
        videos, _failed_orgs = [], []
    elif channel_ids:
        videos, _failed_orgs = [], []
        for cid in channel_ids:
            found, failed = load_past_videos(tuple(selected_orgs), past_days, cid)
            videos += found
            _failed_orgs += failed
    else:
        videos, _failed_orgs = load_past_videos(tuple(selected_orgs), past_days)
else:
    videos, _failed_orgs = load_videos(tuple(selected_orgs))
if _failed_orgs:
    st.error(
        f"Holodexからデータを取得できませんでした: {', '.join(_failed_orgs)}"
        "(APIキー未設定/無効、またはHolodex側の障害の可能性)"
    )
videos = dedupe_videos(videos)
_diag = [("取得(重複除去後)", len(videos))]
_diag_orgs = sorted({str(v.get("_org", "")) for v in videos})

# チャンネル自身の本来のorgが Nijisanji/Hololive 以外(774inc等)のものは、
# コラボ配信などで紛れ込むことがあるため非表示にする。
videos = [
    v for v in videos
    if any(o.lower() in v.get("_org", "").lower().split("/") for o in ORGS)
]
_diag.append(("箱フィルタ後", len(videos)))

# 複数org(例: "Nijisanji/Hololive")にまたがって出てくるチャンネルは、
# 正規のコラボではなくHolodex側の分類ミスであるケースがほとんどのため、
# ホワイトリスト(ALLOWED_CROSS_ORG_CHANNELS)に無いものは一旦まとめて非表示にする。
videos = [
    v for v in videos
    if "/" not in v.get("_org", "")
    or is_allowed_cross_org(v.get("channel", {}).get("name", ""))
]

# ホロスターズ(ホロライブの男性ブランド)を除外
videos = [
    v for v in videos
    if not is_holostars(v.get("channel", {}).get("name", ""))
]

# Holodex側の分類ミスで稀にHololive等に紛れ込むVSPO勢を除外
videos = [
    v for v in videos
    if "vspo" not in v.get("channel", {}).get("name", "").lower()
]

# Holodex側の分類ミスで判明した、無関係なチャンネルを除外
videos = [
    v for v in videos
    if not any(
        excluded in v.get("channel", {}).get("name", "").lower()
        for excluded in MANUALLY_EXCLUDED_CHANNEL_NAMES
    )
]

if not show_en:
    videos = [
        v for v in videos
        if not is_overseas_channel(v.get("channel", {}))
    ]

if favorite:
    videos = [v for v in videos if is_favorite(v.get("channel", {}), favorite)]

if keyword:
    videos = [
        v for v in videos if keyword.lower() in v.get("channel", {}).get("name", "").lower()
    ]

if is_past and title_keyword:
    videos = [
        v for v in videos if title_keyword.lower() in v.get("title", "").lower()
    ]

_diag.append(("全フィルタ後", len(videos)))
with st.sidebar.expander("🛠 診断情報"):
    for _k, _n in _diag:
        st.write(f"{_k}: {_n}件")
    st.write("検出したorg値:", _diag_orgs)
    st.write("APIキー設定:", "あり" if _get_api_key() else "なし")
    st.write("取得失敗org:", _failed_orgs or "なし")

live_videos_raw = [v for v in videos if v.get("status") == "live"]
upcoming_videos = [v for v in videos if v.get("status") == "upcoming"]

# 配信中(status="live")のまま何時間も更新されていないものは、Holodex側が
# 終了検知に失敗している古いデータの可能性が高いので除外する。
STALE_LIVE_THRESHOLD = timedelta(hours=8)
now_jst = datetime.now(JST)
live_videos = []
for v in live_videos_raw:
    dt = parse_start(v)
    if dt and (now_jst - dt) > STALE_LIVE_THRESHOLD:
        continue
    live_videos.append(v)

# 日付ごとにグルーピング(配信予定用)。予定時刻を過ぎてまだliveになっていない
# ものは「押し配信(遅延)」として別枠にする。ただし何時間も放置されている
# ものはHolodex側のデータが更新されていない古いゴミの可能性が高いので除外する。
STALE_THRESHOLD = timedelta(hours=3)
now_jst = datetime.now(JST)
by_date = defaultdict(list)
overdue = []
for v in upcoming_videos:
    dt = parse_start(v)
    if not dt:
        continue
    diff = now_jst - dt
    if diff > STALE_THRESHOLD:
        continue  # 古すぎるデータは表示しない
    if dt < now_jst:
        overdue.append((dt, v))
    else:
        by_date[dt.date()].append((dt, v))
overdue.sort(key=lambda pair: pair[0])

available_dates = sorted(by_date.keys())

with st.sidebar:
    if available_dates and not is_past:
        date_labels = {format_date_header(d): d for d in available_dates}
        selected_labels = st.multiselect(
            "配信予定日で絞る(未選択=全日程)", list(date_labels.keys())
        )
        selected_dates = {date_labels[label] for label in selected_labels} or set(available_dates)
    else:
        selected_dates = set()

    st.divider()
    st.caption("セキュリティ")
    st.markdown(
        "[![CodeQL](https://github.com/kara401478-hash/nijihoro/actions/workflows/codeql.yml/badge.svg)]"
        "(https://github.com/kara401478-hash/nijihoro/actions/workflows/codeql.yml)\n\n"
        "[![Dependency Audit](https://github.com/kara401478-hash/nijihoro/actions/workflows/dependency-audit.yml/badge.svg)]"
        "(https://github.com/kara401478-hash/nijihoro/actions/workflows/dependency-audit.yml)"
    )

displayed_upcoming_count = len(overdue) + sum(len(v) for v in by_date.values())

if not is_past:
    c1, c2 = st.columns(2)
    c1.metric("配信中", len(live_videos))
    c2.metric("配信予定", displayed_upcoming_count)
    st.divider()


def render_video_card(v):
    channel = v.get("channel", {})
    title = html.escape(v.get("title", "(タイトル不明)"))
    video_id = v.get("id")
    org = v.get("_org", "")
    photo = channel.get("photo", "")
    name = html.escape(channel.get("name", "不明"))
    thumb = f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
    url = f"https://www.youtube.com/watch?v={video_id}"

    st.markdown(
        f"""
        <div class="vtube-card">
          <img class="vtube-thumb" src="{thumb}">
          <div class="vtube-body">
            <div class="vtube-org">[{org}]</div>
            <div class="vtube-channel-row">
              <img class="vtube-avatar" src="{photo}">
              <span class="vtube-name">{name}</span>
            </div>
            <a href="{url}" target="_blank" class="vtube-title">{title}</a>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# --- 過去の配信(新しい順・日付ごと) ---
PAST_PAGE_SIZE = 60


def render_past_section(items):
    dated = [(parse_start(v) or parse_available(v), v) for v in items]
    dated = sorted(
        [p for p in dated if p[0]], key=lambda p: p[0], reverse=True
    )
    st.subheader(f"📼 過去の配信({len(dated)}件)")
    if not dated:
        st.info("条件に合う配信が見つかりませんでした。")
        return

    pages = (len(dated) - 1) // PAST_PAGE_SIZE + 1
    page = 1
    if pages > 1:
        page = st.selectbox(f"ページ(全{pages}ページ)", range(1, pages + 1))
    first = (page - 1) * PAST_PAGE_SIZE

    grouped = defaultdict(list)
    for dt, v in dated[first:first + PAST_PAGE_SIZE]:
        grouped[dt.date()].append(v)

    for d, vids in grouped.items():
        st.markdown(f"### {format_date_header(d)}")
        cols = st.columns(3)
        for i, v in enumerate(vids):
            with cols[i % 3]:
                render_video_card(v)


if is_past:
    render_past_section(videos)
    st.stop()

# --- 配信中セクション(常に上部・日付フィルタの影響を受けない) ---
if status_filter in ("すべて", "配信中のみ") and live_videos:
    st.subheader("🔴 現在、配信中！")
    cols = st.columns(3)
    for i, v in enumerate(live_videos):
        with cols[i % 3]:
            render_video_card(v)
    st.divider()

# --- 押し配信(予定時刻を過ぎたがまだ開始していない) ---
if status_filter in ("すべて", "配信予定のみ") and overdue:
    st.subheader("⏰ まもなく開始？(予定時刻超過)")
    cols = st.columns(3)
    for i, (dt, v) in enumerate(overdue):
        with cols[i % 3]:
            render_video_card(v)
    st.divider()

# --- 配信予定セクション(日付→時間帯でグルーピング) ---
if status_filter in ("すべて", "配信予定のみ"):
    st.subheader("🕒 今後の予定")
    if not available_dates:
        st.info("配信予定が見つかりませんでした。")
    for date in available_dates:
        if date not in selected_dates:
            continue
        st.markdown(f"### {format_date_header(date)}")

        by_time = defaultdict(list)
        for dt, v in by_date[date]:
            by_time[dt.strftime("%H:%M")].append(v)

        for time_str in sorted(by_time.keys()):
            st.markdown(
                f"<div style='background:#1f77b4;color:white;padding:6px 12px;"
                f"border-radius:6px;font-weight:bold;margin:8px 0;'>{time_str} 〜</div>",
                unsafe_allow_html=True,
            )
            vids = by_time[time_str]
            cols = st.columns(min(len(vids), 3) or 1)
            for i, v in enumerate(vids):
                with cols[i % len(cols)]:
                    render_video_card(v)
        st.divider()

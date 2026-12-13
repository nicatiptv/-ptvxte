import os
import re
import secrets
import time
from urllib.parse import unquote
from flask import Flask, jsonify, redirect, request
import requests

app = Flask(__name__)

# Təsadüfi giriş məlumatları (mühit dəyişəni verilməsə, işə düşəndə avtomatik yaranır)
ACTIVE_USERNAME = os.getenv("XTREAM_USER") or f"user_{secrets.token_hex(3)}"
ACTIVE_PASSWORD = os.getenv("XTREAM_PASS") or secrets.token_hex(5)

# M3U mənbəyi: birbaşa URL və ya lokal playlist.m3u faylı
M3U_SOURCE = os.getenv("M3U_SOURCE", "playlist.m3u")

# Xarici host/port məlumatları
SERVER_HOST = os.getenv("SERVER_HOST", "localhost")
SERVER_PORT = os.getenv("PORT", "5000")

# Keş vaxtı (saniyə ilə)
CACHE_TTL = int(os.getenv("CACHE_TTL", "300"))
_cache = {"timestamp": 0.0, "categories": [], "streams": []}


def load_m3u_content() -> str:
  if M3U_SOURCE.startswith(("http://", "https://")):
    resp = requests.get(M3U_SOURCE, timeout=15)
    resp.raise_for_status()
    return resp.text
  if os.path.exists(M3U_SOURCE):
    with open(M3U_SOURCE, "r", encoding="utf-8", errors="ignore") as f:
      return f.read()
  return ""


def parse_m3u(content: str):
  lines = [line.strip() for line in content.splitlines() if line.strip()]
  categories = {}
  streams = []
  current_extinf = None
  stream_counter = 1

  for line in lines:
    if line.startswith("#EXTINF:"):
      current_extinf = line
    elif not line.startswith("#") and current_extinf is not None:
      name_part = (
          current_extinf.split(",", 1)[1].strip()
          if "," in current_extinf
          else f"Channel {stream_counter}"
      )
      group_match = re.search(r'group-title="([^"]*)"', current_extinf)
      logo_match = re.search(r'tvg-logo="([^"]*)"', current_extinf)

      group_title = (
          group_match.group(1).strip()
          if group_match and group_match.group(1).strip()
          else "General"
      )
      tvg_logo = logo_match.group(1).strip() if logo_match else ""

      if group_title not in categories:
        categories[group_title] = str(len(categories) + 1)

      streams.append({
          "num": stream_counter,
          "name": name_part,
          "stream_type": "live",
          "stream_id": stream_counter,
          "stream_icon": tvg_logo,
          "epg_channel_id": None,
          "added": str(int(time.time())),
          "category_id": categories[group_title],
          "category_name": group_title,
          "tv_archive": 0,
          "direct_source": line,
          "tv_archive_duration": 0,
      })
      stream_counter += 1
      current_extinf = None

  category_list = [
      {"category_id": cid, "category_name": cname, "parent_id": 0}
      for cname, cid in categories.items()
  ]
  return category_list, streams


def get_playlist_data(force_refresh: bool = False):
  now = time.time()
  if (
      not force_refresh
      and _cache["streams"]
      and (now - _cache["timestamp"]) < CACHE_TTL
  ):
    return _cache["categories"], _cache["streams"]

  content = load_m3u_content()
  categories, streams = parse_m3u(content)
  _cache["timestamp"] = now
  _cache["categories"] = categories
  _cache["streams"] = streams
  return categories, streams


def is_authorized(username: str, password: str) -> bool:
  return username == ACTIVE_USERNAME and password == ACTIVE_PASSWORD


@app.route("/")
def home():
  return jsonify({
      "status": "running",
      "endpoints": [
          "/player_api.php",
          "/live/<username>/<password>/<stream_id>.ts",
          "/new-credentials",
      ],
  })


@app.route("/new-credentials", methods=["POST", "GET"])
def new_credentials():
  """Yeni təsadüfi istifadəçi adı və şifrə yaradır (yalnız cari məlumatı bilənlər üçün)."""
  global ACTIVE_USERNAME, ACTIVE_PASSWORD
  user = request.values.get("username", "")
  pwd = request.values.get("password", "")
  if not is_authorized(user, pwd):
    return jsonify({"error": "Unauthorized"}), 401

  ACTIVE_USERNAME = f"user_{secrets.token_hex(3)}"
  ACTIVE_PASSWORD = secrets.token_hex(5)
  return jsonify({"username": ACTIVE_USERNAME, "password": ACTIVE_PASSWORD})


@app.route("/player_api.php", methods=["GET", "POST"])
def player_api():
  username = request.values.get("username", "")
  password = request.values.get("password", "")
  action = request.values.get("action", "")

  if not is_authorized(username, password):
    return (
        jsonify(
            {"user_info": {"auth": 0, "status": "Invalid credentials"}}
        ),
        401,
    )

  categories, streams = get_playlist_data()

  if action == "get_live_categories":
    return jsonify(categories)

  if action == "get_live_streams":
    category_id = request.values.get("category_id")
    if category_id:
      return jsonify(
          [s for s in streams if s["category_id"] == str(category_id)]
      )
    return jsonify(streams)

  now_ts = int(time.time())
  return jsonify({
      "user_info": {
          "username": username,
          "password": password,
          "message": "OK",
          "auth": 1,
          "status": "Active",
          "exp_date": None,
          "is_trial": "0",
          "active_cons": "0",
          "created_at": str(now_ts),
          "max_connections": "1",
          "allowed_output_formats": ["ts", "m3u8"],
      },
      "server_info": {
          "url": SERVER_HOST,
          "port": str(SERVER_PORT),
          "https_port": str(SERVER_PORT),
          "server_protocol": "http",
          "rtmp_port": "",
          "timezone": "Asia/Baku",
          "timestamp_now": now_ts,
          "time_now": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
      },
  })


@app.route("/live/<username>/<password>/<stream_file>")
def live_stream(username: str, password: str, stream_file: str):
  if not is_authorized(username, password):
    return "Unauthorized", 401

  stream_id_str = os.path.splitext(unquote(stream_file))[0]
  if not stream_id_str.isdigit():
    return "Invalid stream ID", 400

  stream_id = int(stream_id_str)
  _, streams = get_playlist_data()

  for stream in streams:
    if stream["stream_id"] == stream_id:
      return redirect(stream["direct_source"], code=302)

  return "Stream not found", 404


if __name__ == "__main__":
  app.run(host="0.0.0.0", port=int(SERVER_PORT), debug=False)

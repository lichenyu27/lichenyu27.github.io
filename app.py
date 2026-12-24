#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""营养午餐作品上传后端：Flask 托管静态页 + 上传 / 修改 / 删除接口，转码后提交 GitHub。"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from hmac import compare_digest

from flask import Flask, jsonify, request, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_CANDIDATE = os.environ.get("REPO_DIR") or "/root/.codebuddy/artifact/work/repo"
REPO_DIR = _REPO_CANDIDATE if os.path.isdir(os.path.join(_REPO_CANDIDATE, ".git")) else BASE_DIR
CODES_FILE = os.environ.get("UPLOAD_CODES_FILE", "/root/.codebuddy/artifact/work/upload_codes.json")

TZ = timezone(timedelta(hours=8))
MAX_FILE_BYTES = 30 * 1024 * 1024
MAX_AUDIO_SECONDS = 600
MAX_DISHES = 12
DISH_MAX_LEN = 20
NAME_MAX_LEN = 20

BASE_GROUPS = {
    1: "林霄树卫",
    2: "山阴豫才",
    3: "组名待填写",
    4: "弋云梦梵",
    5: "破冰掀浪",
    6: "水墨云图",
    7: "组名待填写",
    8: "喜新玫瑰",
}

# 第 3、7 组没有预设组名：上传时由本组自己填写，不接受占位名
CUSTOM_NAME_GROUPS = {3, 7}
PLACEHOLDER_NAMES = {"组名待填写", "自愿放弃", "暂未收录"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_BYTES + 2 * 1024 * 1024
_upload_lock = threading.Lock()


# ---------------- 工具 ----------------
def now_iso():
    return datetime.now(TZ).isoformat(timespec="seconds")


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load_codes():
    data = read_json(CODES_FILE, {})
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def verify_code(n, raw_code):
    """校验小组口令；通过返回空字符串，失败返回错误文案。"""
    expect = load_codes().get(str(n), "")
    if not expect:
        return "服务器还没配置小组口令，请联系管理员"
    code = (raw_code or "").strip()
    if not code or not compare_digest(code, expect):
        return "小组口令不对，请找老师或第 4 组确认"
    return ""


def load_index():
    idx = read_json(os.path.join(REPO_DIR, "data", "groups", "index.json"))
    if not isinstance(idx, dict) or not isinstance(idx.get("groups"), dict):
        idx = {"groups": {}}
    groups = idx["groups"]
    for n in range(1, 9):
        key = str(n)
        if key not in groups or not isinstance(groups.get(key), dict):
            groups[key] = {"name": BASE_GROUPS[n], "hasContent": False}
        groups[key].setdefault("name", BASE_GROUPS[n])
        groups[key].setdefault("hasContent", False)
    return idx


def git(args, timeout=90):
    return subprocess.run(
        ["git", "-C", REPO_DIR] + args,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def sync_to_base(rel_paths):
    """把仓库里的文件同步到运行目录（二者不同时）；仓库里已删除的文件同步删除。"""
    if os.path.realpath(BASE_DIR) == os.path.realpath(REPO_DIR):
        return
    for rel in rel_paths:
        src = os.path.join(REPO_DIR, rel)
        dst = os.path.join(BASE_DIR, rel)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        elif os.path.isfile(dst):
            os.remove(dst)


def fail(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


# ---------------- 静态页面 ----------------
@app.route("/")
def page_root():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/healthz")
def healthz():
    return "ok"


@app.route("/<path:path>")
def static_files(path):
    if path.startswith(".") or path.startswith("api/"):
        return fail("not found", 404)
    if path in ("app.py", "requirements.txt"):
        return fail("not found", 404)
    full = os.path.realpath(os.path.join(BASE_DIR, path))
    base = os.path.realpath(BASE_DIR)
    if not full.startswith(base + os.sep) and full != base:
        return fail("not found", 404)
    if os.path.isfile(full):
        return send_from_directory(BASE_DIR, path)
    return fail("not found", 404)


@app.after_request
def add_cors(resp):
    if request.path.startswith("/api/"):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def api_options(_any):
    return ("", 204)


# ---------------- API ----------------
@app.route("/api/index")
def api_index():
    return jsonify(load_index())


@app.route("/api/group/<int:n>")
def api_group(n):
    if n < 1 or n > 8:
        return fail("小组编号不正确", 404)
    data = read_json(os.path.join(REPO_DIR, "data", "groups", f"{n}.json"))
    if not data:
        return fail("这一组还没有上传内容", 404)
    return jsonify(data)


@app.errorhandler(413)
def too_large(_e):
    return fail("文件太大了，单个音频不能超过 30MB", 413)


@app.route("/api/upload", methods=["POST"])
def api_upload():
    # ---- 基础字段 ----
    try:
        n = int(request.form.get("group", "0"))
    except Exception:
        return fail("请选择小组")
    if n < 1 or n > 8:
        return fail("请选择 1~8 组")

    code_err = verify_code(n, request.form.get("code"))
    if code_err:
        return fail(code_err, 403)

    name = re.sub(r"[\x00-\x1f\x7f]", "", (request.form.get("name") or "").strip())[:NAME_MAX_LEN]
    if not name:
        return fail("请填写你们组的组名" if n in CUSTOM_NAME_GROUPS else "请填写小组名")
    if n in CUSTOM_NAME_GROUPS and name in PLACEHOLDER_NAMES:
        return fail("请填写你们组自己的组名")

    try:
        dishes_raw = json.loads(request.form.get("dishes") or "[]")
    except Exception:
        dishes_raw = []
    if not isinstance(dishes_raw, list):
        dishes_raw = []
    dishes, seen = [], set()
    for d in dishes_raw:
        if not isinstance(d, str):
            continue
        d = re.sub(r"[\x00-\x1f\x7f]", "", d).strip()[:DISH_MAX_LEN]
        if d and d not in seen:
            seen.add(d)
            dishes.append(d)
    if not dishes:
        return fail("请至少添加 1 道菜品")
    if len(dishes) > MAX_DISHES:
        return fail(f"菜品最多 {MAX_DISHES} 道")

    # ---- 音频文件（可选，不传则保留原录音或保持无录音） ----
    f = request.files.get("audio")
    has_new_audio = f is not None and bool(f.filename)
    orig_name = os.path.basename(f.filename) if has_new_audio else None
    if has_new_audio and not orig_name.lower().endswith(".mp3"):
        return fail("只支持 MP3 格式，请先用格式工厂网页版转成 MP3 再上传", 400)

    tmpdir = tempfile.mkdtemp(prefix="lunch_up_")
    try:
        out_path = None
        new_duration = 0.0
        if has_new_audio:
            src_path = os.path.join(tmpdir, "in.mp3")
            f.save(src_path)
            size = os.path.getsize(src_path)
            if size <= 0:
                return fail("音频文件是空的")
            if size > MAX_FILE_BYTES:
                return fail("文件太大了，单个音频不能超过 30MB")

            with open(src_path, "rb") as fh:
                head = fh.read(4)
            is_mp3 = head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
            if not is_mp3:
                return fail("这个文件不是真正的 MP3，请用格式工厂重新转换")

            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                 "stream=codec_name:format=duration", "-of", "json", src_path],
                capture_output=True, text=True, timeout=40,
            )
            try:
                pinfo = json.loads(probe.stdout or "{}")
            except Exception:
                pinfo = {}
            streams = pinfo.get("streams") or []
            if not streams or streams[0].get("codec_name") != "mp3":
                return fail("这个文件不是 MP3 音频，请用格式工厂重新转换")
            try:
                duration = float((pinfo.get("format") or {}).get("duration") or 0)
            except Exception:
                duration = 0
            if duration <= 0:
                return fail("读不出音频时长，文件可能已损坏")
            if duration > MAX_AUDIO_SECONDS:
                return fail("音频太长了，请控制在 10 分钟以内")

            out_path = os.path.join(tmpdir, "out.mp3")
            ff = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", src_path, "-vn", "-map_metadata", "-1",
                 "-codec:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-ac", "1", out_path],
                capture_output=True, text=True, timeout=120,
            )
            if ff.returncode != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
                return fail("音频转码失败，请换一个 MP3 文件再试")

            probe2 = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", out_path],
                capture_output=True, text=True, timeout=30,
            )
            try:
                new_duration = round(float(probe2.stdout.strip()), 1)
            except Exception:
                new_duration = round(duration, 1)

        # ---- 加锁写入仓库并推送 ----
        with _upload_lock:
            pull = git(["pull", "--rebase", "origin", "main"])
            if pull.returncode != 0:
                return fail("暂时连不上 GitHub，请稍后再试", 502)

            rel_audio = f"audio/groups/{n}.mp3"
            rel_data = f"data/groups/{n}.json"
            rel_index = "data/groups/index.json"
            abs_audio = os.path.join(REPO_DIR, rel_audio)
            abs_data = os.path.join(REPO_DIR, rel_data)
            abs_index = os.path.join(REPO_DIR, rel_index)

            existing = read_json(abs_data)
            updated = isinstance(existing, dict)

            final_audio = None
            if has_new_audio:
                os.makedirs(os.path.dirname(abs_audio), exist_ok=True)
                shutil.copyfile(out_path, abs_audio)
                final_audio = {"audio": rel_audio, "audioName": orig_name, "duration": new_duration}
            elif updated and existing.get("audio") and os.path.isfile(os.path.join(REPO_DIR, str(existing["audio"]))):
                # 修改菜单但没传新音频：保留原录音
                final_audio = {
                    "audio": existing["audio"],
                    "audioName": existing.get("audioName") or os.path.basename(str(existing["audio"])),
                    "duration": existing.get("duration") or 0,
                }
            elif os.path.isfile(abs_audio):
                os.remove(abs_audio)

            stamp = now_iso()
            record = {
                "group": n,
                "name": name,
                "dishes": dishes,
                "audio": final_audio["audio"] if final_audio else None,
                "audioName": final_audio["audioName"] if final_audio else None,
                "duration": final_audio["duration"] if final_audio else 0,
                "updatedAt": stamp,
            }
            write_json(abs_data, record)

            idx = load_index()
            idx["groups"][str(n)] = {
                "name": name,
                "hasContent": True,
                "hasAudio": bool(final_audio),
                "count": len(dishes),
                "updatedAt": stamp,
            }
            write_json(abs_index, idx)

            add = git(["add", "-A", "--", "data/groups", "audio/groups"])
            if add.returncode != 0:
                git(["reset", "--hard", "HEAD"])
                return fail("写入仓库失败，请稍后再试", 500)
            verb = "修改" if updated else "上传"
            if has_new_audio:
                what = "菜单与音频"
            elif final_audio:
                what = "菜单（保留原录音）"
            else:
                what = "菜单"
            commit = git(["commit", "-m", f"第 {n} 组「{name}」{verb}{what}"])
            if commit.returncode != 0 and "nothing to commit" not in (commit.stdout + commit.stderr):
                git(["reset", "--hard", "HEAD"])
                return fail("提交失败，请稍后再试", 500)
            push = git(["push", "origin", "main"], timeout=120)
            if push.returncode != 0:
                git(["pull", "--rebase", "origin", "main"])
                push = git(["push", "origin", "main"], timeout=120)
            if push.returncode != 0:
                git(["reset", "--hard", "origin/main"])
                return fail("推送到 GitHub 失败，请稍后再试", 502)

            sync_to_base([rel_audio, rel_data, rel_index])

        final_duration = final_audio["duration"] if final_audio else 0
        return jsonify({"ok": True, "group": n, "name": name, "dishes": dishes,
                        "duration": final_duration, "hasAudio": bool(final_audio),
                        "updated": updated, "url": f"./?group={n}"})
    except subprocess.TimeoutExpired:
        return fail("音频处理超时，请换一个短一点的 MP3 再试", 500)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@app.route("/api/delete", methods=["POST"])
def api_delete():
    try:
        n = int(request.form.get("group", "0"))
    except Exception:
        return fail("请选择小组")
    if n < 1 or n > 8:
        return fail("请选择 1~8 组")

    code_err = verify_code(n, request.form.get("code"))
    if code_err:
        return fail(code_err, 403)

    with _upload_lock:
        pull = git(["pull", "--rebase", "origin", "main"])
        if pull.returncode != 0:
            return fail("暂时连不上 GitHub，请稍后再试", 502)

        rel_audio = f"audio/groups/{n}.mp3"
        rel_data = f"data/groups/{n}.json"
        rel_index = "data/groups/index.json"
        abs_audio = os.path.join(REPO_DIR, rel_audio)
        abs_data = os.path.join(REPO_DIR, rel_data)
        abs_index = os.path.join(REPO_DIR, rel_index)

        if not os.path.isfile(abs_data):
            return fail("这一组还没有上传作品", 404)

        existing = read_json(abs_data) or {}
        idx = load_index()
        gname = (idx["groups"].get(str(n)) or {}).get("name") or existing.get("name") or BASE_GROUPS[n]

        for pth in (abs_data, abs_audio):
            if os.path.isfile(pth):
                os.remove(pth)
        # 3、7 组没有预设组名：删除后回到「组名待填写」，下次上传重新填写
        reset_name = BASE_GROUPS[n] if n in CUSTOM_NAME_GROUPS else gname
        idx["groups"][str(n)] = {"name": reset_name, "hasContent": False}
        write_json(abs_index, idx)

        add = git(["add", "-A", "--", "data/groups", "audio/groups"])
        if add.returncode != 0:
            git(["reset", "--hard", "HEAD"])
            return fail("写入仓库失败，请稍后再试", 500)
        commit = git(["commit", "-m", f"第 {n} 组「{gname}」删除作品"])
        if commit.returncode != 0 and "nothing to commit" not in (commit.stdout + commit.stderr):
            git(["reset", "--hard", "HEAD"])
            return fail("提交失败，请稍后再试", 500)
        push = git(["push", "origin", "main"], timeout=120)
        if push.returncode != 0:
            git(["pull", "--rebase", "origin", "main"])
            push = git(["push", "origin", "main"], timeout=120)
        if push.returncode != 0:
            git(["reset", "--hard", "origin/main"])
            return fail("推送到 GitHub 失败，请稍后再试", 502)

        sync_to_base([rel_audio, rel_data, rel_index])

    return jsonify({"ok": True, "group": n, "name": gname})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    app.run(host="0.0.0.0", port=port, threaded=True)

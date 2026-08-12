"""
Vercel Python 서버리스 함수. 본인 인스타그램 계정(IG_USERNAME 환경변수로 고정)의
팔로워/팔로잉만 조회한다. 다른 계정을 대상으로 조회하는 기능은 의도적으로 넣지 않았다
— 아이디를 입력받아 아무 계정이나 조회하게 만들면 공개 스크래핑 서비스가 되어버리기
때문에, 이 함수가 다룰 수 있는 대상은 서버에 등록된 계정 하나로 고정한다.

시간 제한(Vercel 함수 실행 제한) 안에 다 못 가져올 수 있어서, instaloader의
freeze()/thaw()로 중단 지점을 저장했다가 다음 요청에서 이어받는다.
"""

import json
import os
import time
from http.server import BaseHTTPRequestHandler

import instaloader
from instaloader.nodeiterator import FrozenNodeIterator

CHUNK_SECONDS = 20


def build_loader():
    L = instaloader.Instaloader(
        quiet=True,
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
    )
    username = os.environ["IG_USERNAME"]
    sessionid = os.environ["IG_SESSIONID"]
    csrftoken = os.environ.get("IG_CSRFTOKEN", "")
    ds_user_id = os.environ.get("IG_DS_USER_ID", "")

    cookies = {"sessionid": sessionid}
    if csrftoken:
        cookies["csrftoken"] = csrftoken
    if ds_user_id:
        cookies["ds_user_id"] = ds_user_id

    L.context._session.cookies.update(cookies)
    if csrftoken:
        L.context._session.headers.update({"X-CSRFToken": csrftoken})
    L.context.username = username
    return L, username


def get_iterator(profile, list_type: str):
    if list_type == "followers":
        return profile.get_followers()
    if list_type == "following":
        return profile.get_followees()
    raise ValueError("list_type은 followers 또는 following 이어야 합니다.")


def profile_to_row(p):
    return {
        "username": p.username,
        "full_name": p.full_name,
        "is_private": p.is_private,
        "is_verified": p.is_verified,
    }


class handler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._send_json(400, {"error": "잘못된 요청입니다."})
            return

        if req.get("password") != os.environ.get("ACCESS_PASSWORD"):
            self._send_json(401, {"error": "비밀번호가 올바르지 않습니다."})
            return

        list_type = req.get("list_type")
        if list_type not in ("followers", "following"):
            self._send_json(400, {"error": "list_type은 followers 또는 following 이어야 합니다."})
            return

        try:
            L, username = build_loader()
            profile = instaloader.Profile.from_username(L.context, username)
            it = get_iterator(profile, list_type)

            frozen = req.get("frozen")
            if frozen:
                it.thaw(FrozenNodeIterator(**frozen))

            rows = []
            deadline = time.time() + CHUNK_SECONDS
            done = False
            while time.time() < deadline:
                try:
                    rows.append(profile_to_row(next(it)))
                except StopIteration:
                    done = True
                    break

            result = {
                "rows": rows,
                "done": done,
                "total": profile.followers if list_type == "followers" else profile.followees,
            }
            if not done:
                result["frozen"] = it.freeze()._asdict()

            self._send_json(200, result)
        except Exception as e:
            self._send_json(500, {"error": str(e)})

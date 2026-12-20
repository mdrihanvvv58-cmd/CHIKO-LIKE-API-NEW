from flask import Flask, request, jsonify
import asyncio
import os
import time
import binascii
import base64
import json

import aiohttp
import requests
import urllib3

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from google.protobuf.json_format import MessageToJson
from google.protobuf.message import DecodeError

import like_pb2
import like_count_pb2
import uid_generator_pb2

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)

# ===================== OB56 CRYPTO =====================
OB56_KEY = b"4>!?DMF*4U+:T$.4"
OB56_IV = b"tru1*eN!tIC.b}j~"

RELEASE_VERSION = "OB56"
UNITY_VERSION = "2018.4.11f1"
UA_ANDROID = "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)"


def load_tokens():
    for fname in ("tokens.json", "token.json"):
        try:
            with open(fname, "r", encoding="utf-8") as f:
                tokens = json.load(f)
            if tokens:
                return tokens
        except Exception as e:
            app.logger.error(f"Error loading {fname}: {e}")
    return None


def encrypt_message(plaintext: bytes):
    try:
        cipher = AES.new(OB56_KEY, AES.MODE_CBC, OB56_IV)
        padded = pad(plaintext, AES.block_size)
        return binascii.hexlify(cipher.encrypt(padded)).decode("utf-8")
    except Exception as e:
        app.logger.error(f"Error encrypting message: {e}")
        return None


def create_protobuf_message(user_id, region):
    try:
        message = like_pb2.like()
        message.uid = int(user_id)
        message.region = region
        return message.SerializeToString()
    except Exception as e:
        app.logger.error(f"Error creating protobuf message: {e}")
        return None


def create_protobuf(uid):
    try:
        message = uid_generator_pb2.uid_generator()
        message.saturn_ = int(uid)
        message.garena = 1
        return message.SerializeToString()
    except Exception as e:
        app.logger.error(f"Error creating uid protobuf: {e}")
        return None


def enc(uid):
    protobuf_data = create_protobuf(uid)
    if protobuf_data is None:
        return None
    return encrypt_message(protobuf_data)


def decode_protobuf(binary: bytes):
    for off in (0, 4, 8, 12, 16, 32, 64):
        try:
            items = like_count_pb2.Info()
            items.ParseFromString(binary[off:])
            if getattr(items, "AccountInfo", None):
                return items
        except DecodeError:
            continue
        except Exception:
            continue
    return None


def _headers(token: str):
    return {
        "User-Agent": UA_ANDROID,
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Expect": "100-continue",
        "X-Unity-Version": UNITY_VERSION,
        "X-GA": "v1 1",
        "X-GA-SV": str(int(time.time())),
        "ReleaseVersion": RELEASE_VERSION,
    }


def _run_async(coro):
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.close()
        except Exception:
            pass


async def send_request(encrypted_uid: str, token: str, url: str):
    try:
        edata = bytes.fromhex(encrypted_uid)
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=edata, headers=_headers(token)) as response:
                if response.status != 200:
                    txt = await response.text()
                    app.logger.error(f"send_request HTTP {response.status}: {txt[:200]}")
                    return response.status
                return await response.text()
    except Exception as e:
        app.logger.error(f"Exception in send_request: {e}")
        return None


async def send_multiple_requests(uid, server_name, url):
    try:
        protobuf_message = create_protobuf_message(uid, server_name)
        if protobuf_message is None:
            return None
        encrypted_uid = encrypt_message(protobuf_message)
        if encrypted_uid is None:
            return None

        tokens = load_tokens()
        if not tokens:
            app.logger.error("Failed to load tokens or list empty.")
            return None

        tasks = []
        # tokens.json-এর সব টোকেন, কোনো লিমিট নেই
        for item in tokens:
            token = item.get("token") if isinstance(item, dict) else item
            if token:
                tasks.append(send_request(encrypted_uid, token, url))

        if not tasks:
            app.logger.error("No valid tokens found.")
            return None

        return await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as e:
        app.logger.error(f"Exception in send_multiple_requests: {e}")
        return None


def make_request(encrypt_hex, server_name, token):
    try:
        if server_name == "IND":
            url = "https://client.ind.freefiremobile.com/GetPlayerPersonalShow"
        elif server_name in {"BR", "US", "SAC", "NA"}:
            url = "https://client.us.freefiremobile.com/GetPlayerPersonalShow"
        else:
            url = "https://clientbp.ppmainecoonghj.com/GetPlayerPersonalShow"

        edata = bytes.fromhex(encrypt_hex)
        response = requests.post(
            url, data=edata, headers=_headers(token), verify=False, timeout=12
        )
        if response.status_code != 200:
            app.logger.error(
                f"GetPlayerPersonalShow HTTP {response.status_code}: {response.text[:200]}"
            )
            return None
        return decode_protobuf(response.content)
    except Exception as e:
        app.logger.error(f"Error in make_request: {e}")
        return None


def _server_from_token(token: str) -> str:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
        return (decoded.get("lock_region") or "").upper()
    except Exception as e:
        app.logger.error(f"decode token error: {e}")
        return ""


@app.route("/", methods=["GET"])
def index():
    return jsonify({
        "credit": "https://t.me/CHIKO_XR",
        "message": "Free Fire Like API (OB56)",
        "status": "API is running",
        "endpoints": "/like?uid=<uid> or /like?uid=<uid>&server_name=<server_name>",
        "example": "/like?uid=123456789 or /like?uid=123456789&server_name=BD",
    })


@app.route("/like", methods=["GET"])
def handle_requests():
    uid = request.args.get("uid")
    if not uid:
        return jsonify({"error": "UID is required"}), 400

    try:
        tokens = load_tokens()
        if not tokens:
            return jsonify({"error": "Failed to load tokens."}), 500

        token = tokens[0].get("token") if isinstance(tokens[0], dict) else tokens[0]
        if not token:
            return jsonify({"error": "No token in tokens.json."}), 500

        server_name = (request.args.get("server_name") or "").upper()
        if not server_name:
            server_name = _server_from_token(token)
        if not server_name:
            return jsonify({"error": "server_name could not be determined"}), 400

        encrypted_uid = enc(uid)
        if encrypted_uid is None:
            return jsonify({"error": "Encryption of UID failed."}), 500

        before = make_request(encrypted_uid, server_name, token)
        if before is None:
            return jsonify({
                "error": "Failed to retrieve player info. "
                         "Token may be expired/invalid — update tokens.json (OB56)."
            }), 500

        data_before = json.loads(MessageToJson(before))
        before_like = int(data_before.get("AccountInfo", {}).get("Likes", 0) or 0)

        if server_name == "IND":
            url = "https://client.ind.freefiremobile.com/LikeProfile"
        elif server_name in {"BR", "US", "SAC", "NA"}:
            url = "https://client.us.freefiremobile.com/LikeProfile"
        else:
            url = "https://clientbp.ppmainecoonghj.com/LikeProfile"

        requests_sent = _run_async(send_multiple_requests(uid, server_name, url))

        after = make_request(encrypted_uid, server_name, token)
        if after is None:
            return jsonify({"error": "Failed to retrieve player info after likes."}), 500

        data_after = json.loads(MessageToJson(after))
        info = data_after.get("AccountInfo", {})
        after_like = int(info.get("Likes", 0) or 0)
        player_uid = int(info.get("UID", 0) or 0)
        player_name = str(info.get("PlayerNickname", ""))

        like_given = after_like - before_like

        return jsonify({
            "credit": "https://t.me/CHIKO_XR",
            "LikesGivenByAPI": like_given,
            "LikesafterCommand": after_like,
            "LikesbeforeCommand": before_like,
            "PlayerNickname": player_name,
            "Region": server_name,
            "UID": player_uid,
            "status": 1 if like_given > 0 else 2,
        })
    except Exception as e:
        app.logger.error(f"Error processing request: {e}")
        return jsonify({"error": str(e)}), 500


# Vercel serverless handler
def handler(request, response):
    return app(request.environ, response.start_response)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
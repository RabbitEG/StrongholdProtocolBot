"""Local account authorization and credential storage for the personal model."""
import base64
import fcntl
import hashlib
import json
import os
import re
import secrets
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from . import _LEGACY_PERSONAL
from .settings import _private_write

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
DYNAMIC = "dynamic_agent_client"
# The service defines the OAuth scopes. They are independent of the local UI name.
_PLAN_SCOPE = "chatgpt.tokens.use.direct"
PLAN = {"resource.invoke", _PLAN_SCOPE}
SCOPES = f"openid profile email offline_access resource.invoke {_PLAN_SCOPE}"
INVALID_REFRESH = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                   "refresh_token_invalidated", "refresh_token_reused"}


def _browser(params, port):
    """Only print a local URL. Never log callback codes or URLs with id_token_hint."""
    if not 0 <= port <= 65535:
        raise ValueError("端口范围为 0～65535")
    start = "/start/" + secrets.token_urlsafe(24)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            if self.headers.get("Host") != host:
                return self.send_error(400)
            if target.path == start:
                self.send_response(302)
                self.send_header("Location", ISSUER + "/api/accounts/authorize?" + urlencode(params))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                return
            if target.path != "/auth/callback":
                return self.send_error(404)
            fields = parse_qs(target.query, keep_blank_values=True)
            if fields.get("state") != [params["state"]] or any(len(v) != 1 for v in fields.values()):
                return self.send_error(400)
            result.update({key: values[0] for key, values in fields.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write("已收到回调，请回到终端查看授权结果。".encode())

    with HTTPServer(("127.0.0.1", port), Callback) as server:
        host = f"127.0.0.1:{server.server_port}"
        params["redirect_uri"] = f"http://{host}/auth/callback"
        print(f"请在浏览器打开 http://{host}{start} 继续登录个人模型（五分钟内有效）。", flush=True)
        deadline = time.monotonic() + 300
        server.timeout = 1
        Callback.timeout = 5
        while not result:
            if time.monotonic() >= deadline:
                raise ValueError("个人模型登录超时，请重新登录")
            server.handle_request()
    return result


def _verify(client, token, client_id, nonce):
    response = client.get(ISSUER + "/.well-known/jwks.json")
    response.raise_for_status()
    try:
        kid = jwt.get_unverified_header(token)["kid"]
        keys = jwt.PyJWKSet.from_dict(response.json())
        claims = jwt.decode(token, keys[kid].key, algorithms=["RS256"], audience=client_id, issuer=ISSUER,
                            options={"require": ["exp", "sub", "nonce", "iss", "aud"]})
        if (claims["nonce"] != nonce or not claims["sub"] or claims.get("azp", client_id) != client_id
                or (isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and "azp" not in claims)):
            raise ValueError
        return claims["sub"]
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise ValueError("个人模型登录身份校验失败") from None


def _credential_directory():
    parent = Path.home() / ".config" / "stronghold-protocol-bot"
    current = parent / "personal"
    previous = parent / _LEGACY_PERSONAL
    if current.exists() or not previous.exists():
        return current
    if previous.is_symlink():
        raise ValueError("个人模型凭据目录不能使用符号链接")
    try:
        info = previous.stat()
        if not previous.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("个人模型凭据目录应归当前用户所有，权限应为 0700")
        previous.rename(current)
    except FileNotFoundError:
        if not current.is_dir():
            raise
    return current


class PersonalSession:
    def __init__(self, profile="default", *, root=None, proxy=None):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", profile):
            raise ValueError("配置名限 1～48 个英文字母、数字、下划线或短横线")
        self.root = root or _credential_directory()
        self.path = self.root / (profile + ".json")
        self.proxy = proxy

    @contextmanager
    def _locked(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid() or self.root.stat().st_mode & 0o077:
            raise ValueError("个人模型凭据目录应归当前用户所有，权限应为 0700")
        # Lock the directory, not the credential inode replaced by each atomic write.
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            record = {}
            if self.path.exists():
                if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
                    raise ValueError("个人模型凭据文件权限应为 0600")
                record = json.loads(self.path.read_text(encoding="utf8"))
            yield record
        finally:
            os.close(fd)

    def _save(self, record):
        _private_write(self.path, json.dumps(record, ensure_ascii=False))

    def _forget(self, record):
        self._save({k: record[k] for k in ("client_id", "subject")})

    def _exchange(self, client, identity, **grant):
        response = client.post(TOKEN_URL, data=dict(grant, client_id=identity["client_id"], resource=RESOURCE))
        if response.status_code != 200:
            if grant["grant_type"] == "refresh_token" and response.status_code in (400, 401):
                error = response.json().get("error")
                if isinstance(error, dict):
                    error = error.get("code")
                if error in INVALID_REFRESH:
                    self._forget(identity)
                    raise ValueError("个人模型授权已失效，请重新登录")
            raise ValueError(f"个人模型授权请求失败（HTTP {response.status_code}）")
        return response.json()

    def _store_tokens(self, identity, tokens):
        scopes = tokens.get("scope", identity.get("scope", ""))
        if not PLAN.issubset(scopes.split()):
            self._save(dict(client_id=identity["client_id"], subject=identity["subject"], needs_consent=True))
            raise ValueError("尚未允许使用个人模型订阅额度，请重新登录并授权")
        if (str(tokens.get("token_type")).lower() != "bearer" or not tokens.get("access_token")
                or not tokens.get("refresh_token") or int(tokens.get("expires_in", 0)) <= 0):
            raise ValueError("个人模型授权响应缺少有效的凭据或有效期")
        self._save(dict(identity, scope=scopes, access_token=tokens["access_token"],
                        refresh_token=tokens["refresh_token"], expires_at=time.time() + int(tokens["expires_in"])))

    def login(self, port=1455):
        with self._locked() as current:
            path = self.root / "host-id"
            if not path.exists():
                _private_write(path, uuid.uuid4().urn)
            host_id = path.read_text().strip()
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = dict(client_id=current.get("client_id", DYNAMIC), ext_agent_host_id=host_id,
                      response_type="code", scope=SCOPES, resource=RESOURCE, state=secrets.token_urlsafe(32),
                      nonce=secrets.token_urlsafe(32), code_challenge_method="S256", code_challenge=challenge)
        if not current:
            params["agent_name_hint"] = "StrongholdProtocolBot"
        elif current.get("id_token"):
            params["id_token_hint"] = current["id_token"]
        elif current.get("needs_consent"):
            params["prompt"] = "consent"
        callback = _browser(params, port)
        if "error" in callback or not callback.get("code"):
            raise ValueError("个人模型登录已取消或未获授权")
        issued = callback.get("client_id", current.get("client_id"))
        if not issued or issued == DYNAMIC or issued != current.get("client_id", issued):
            raise ValueError("个人模型登录未返回匹配的客户端编号")
        with self._locked() as latest, httpx.Client(proxy=self.proxy, timeout=20) as client:
            if latest != current:
                raise ValueError("登录期间凭据已变动，请重新登录")
            tokens = self._exchange(client, {"client_id": issued}, grant_type="authorization_code",
                                    code=callback["code"], code_verifier=verifier, redirect_uri=params["redirect_uri"])
            subject = _verify(client, tokens.get("id_token", ""), issued, params["nonce"])
            if current and current["subject"] != subject:
                raise ValueError("个人模型账号与当前配置不匹配")
            self._store_tokens(dict(client_id=issued, subject=subject, id_token=tokens["id_token"]), tokens)

    def access_token(self):
        with self._locked() as record:
            if not record.get("refresh_token") or not PLAN.issubset(record.get("scope", "").split()):
                raise ValueError("请先运行 personal login 授权个人模型")
            if record["expires_at"] > time.time() + 60:
                return record["access_token"]
            with httpx.Client(proxy=self.proxy, timeout=20) as client:
                tokens = self._exchange(client, record, grant_type="refresh_token", refresh_token=record["refresh_token"])
                self._store_tokens(record, tokens)
                return tokens["access_token"]

    def logout(self):
        with self._locked() as record:
            if not record.get("refresh_token"):
                return True
            with httpx.Client(proxy=self.proxy, timeout=10) as client:
                for attempt in range(2):
                    try:
                        discovery = client.get(ISSUER + "/.well-known/openid-configuration")
                        discovery.raise_for_status()
                        endpoint = discovery.json()["revocation_endpoint"]
                        if endpoint != ISSUER + "/api/accounts/oauth/revoke":
                            break
                        result = client.post(endpoint, data=dict(client_id=record["client_id"],
                                             token=record["refresh_token"], token_type_hint="refresh_token"))
                        if result.status_code == 200:
                            self._forget(record)
                            return True
                        if result.status_code < 500:
                            break
                    except (httpx.HTTPError, KeyError, ValueError):
                        pass
                    if not attempt:
                        time.sleep(1)
            self._forget(record)
            return False

"""Renew Convoke JWTs using the user's explicitly supplied session cookie."""
import os
import json
import re
import fcntl
import tempfile
import datetime
import requests

COOKIE = "__Secure-better-auth.session_token"
AUTH = "https://convoke.games"
API = "https://api.convoke.games/api/match/history"
STATE = "/data/convoke-session.json"
LOCK = "/data/convoke-session.lock"

def clean(value):
    value = value.strip()
    if value.startswith(COOKIE+"="):
        value=value[len(COOKIE)+1:]
    if not value or len(value)>4096 or not re.fullmatch(r"[!#$%&'*+\-./0-9:<=>?@A-Z\[\]^_`a-z{|}~]+",value):
        raise ValueError("Paste only the Convoke session cookie value, exactly as sent by Firefox.")
    return value

def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def save(data):
    fd, tmp = tempfile.mkstemp(prefix=".convoke-session-",dir="/data")
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(data,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,STATE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def lock():
    fd=os.open(LOCK,os.O_CREAT|os.O_RDWR,0o600)
    f=os.fdopen(fd,"a")
    fcntl.flock(f,fcntl.LOCK_EX)
    return f

def request_token(value):
    # Preserve exact URL encoding; use the proven explicit Cookie header.
    try:
        r=requests.get(AUTH+"/api/auth/token",headers={"Cookie":COOKIE+"="+clean(value),"Accept":"application/json","User-Agent":"Mozilla/5.0","Referer":AUTH+"/"},timeout=20,allow_redirects=False)
    except requests.RequestException:
        raise ValueError("Convoke authentication network request failed") from None
    if r.status_code!=200:
        raise ValueError("Convoke session renewal failed (HTTP %s). Reconnect with a fresh session cookie."%r.status_code)
    token=r.headers.get("token")
    if not token:
        try:
            token=r.json().get("token")
        except (ValueError,AttributeError):
            pass
    if not isinstance(token,str) or not token:
        raise ValueError("Convoke did not return a JWT")
    # Do not adopt unrelated cookies. Keep a rotated session cookie if issued.
    updated=value
    for c in r.cookies:
        if c.name==COOKIE and c.domain.lstrip(".") in ("convoke.games","") and c.value:
            updated=clean(c.value)
    return token,updated

def fetch_history(token):
    try:
        r=requests.get(API,headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"MTGTools/1.0"},params={"limit":50},timeout=30,allow_redirects=False)
    except requests.RequestException:
        raise ValueError("Convoke history network request failed") from None
    if r.status_code!=200:
        return r.status_code,None
    try:
        rows=r.json()["data"]
    except (ValueError,KeyError,TypeError):
        raise ValueError("Unexpected Convoke history response") from None
    if not isinstance(rows,list):
        raise ValueError("Unexpected Convoke history response")
    return 200,rows

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def verified_session(value):
    token,updated=request_token(value)
    status,rows=fetch_history(token)
    if status==401:
        token,updated=request_token(updated)
        status,rows=fetch_history(token)
    if status!=200:
        raise ValueError("Convoke history failed: HTTP %s"%status)
    save({"cookie":updated,"last_verified":now()})
    return rows

def connect(value):
    with lock():
        verified_session(clean(value))

def history():
    with lock():
        state=load()
        value=state.get("cookie") or os.getenv("CONVOKE_SESSION_COOKIE","")
        if value:
            try:
                return verified_session(value)
            except ValueError:
                # Keep the last known cookie for explicit reconnect, not blind retries.
                raise
        token=os.getenv("CONVOKE_TOKEN","").strip()
        if token.lower().startswith("bearer "):
            token=token[7:]
        if not token:
            raise ValueError("Convoke not connected. Add your session cookie in Connection settings.")
        status,rows=fetch_history(token)
        if status!=200:
            raise ValueError("Convoke history failed: HTTP %s. Connect a session cookie to renew automatically."%status)
        return rows

def auth_status():
    state=load()
    if state.get("cookie"):
        return {"mode":"Session saved","last_verified":state.get("last_verified")}
    if os.getenv("CONVOKE_SESSION_COOKIE"):
        return {"mode":"Session configured; not yet verified"}
    if os.getenv("CONVOKE_TOKEN"):
        return {"mode":"Manual bearer token"}
    return {"mode":"Not connected"}

"""Renew Convoke JWTs using the user's explicitly supplied session cookie."""
import os
import json
import re
import fcntl
import tempfile
import datetime
import time
from urllib.parse import quote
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
        raise ValueError("Convoke session renewal failed (HTTP %s). Sign in again with an email code."%r.status_code)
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
    records = {}
    headers = {"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"MTGTools/1.0"}
    for page in range(1,201):
        try:
            r=requests.get(API,headers=headers,params={"page":page,"limit":50},timeout=30,allow_redirects=False)
        except requests.RequestException:
            raise ValueError("Convoke history network request failed on page %s"%page) from None
        if r.status_code!=200:
            return r.status_code,None
        try:
            data=r.json()
            rows=data["data"]
            if not isinstance(rows,list) or int(data["page"])!=page:
                raise ValueError()
            limit=int(data["limit"])
            if limit<1:
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            raise ValueError("Unexpected Convoke history response on page %s"%page) from None
        if not rows:
            return 200,list(records.values())
        before=len(records)
        for row in rows:
            if not isinstance(row,dict) or not (row.get("matchId") or row.get("id")):
                raise ValueError("Missing match identity on Convoke history page %s"%page)
            key=str(row.get("matchId") or row["id"])
            # Prefer the most recently modified version of overlapping records.
            old=records.get(key)
            if old is None or (row.get("lastModifiedAt") or "")>(old.get("lastModifiedAt") or ""):
                records[key]=row
        if len(records)==before:
            raise ValueError("Convoke history pagination repeated a page; completeness cannot be verified.")
        if len(rows)<limit:
            return 200,list(records.values())
    raise ValueError("Convoke history exceeded the 200-page safety limit; no partial history used.")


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
            raise ValueError("Convoke not connected. Sign in with an email code in Connection settings.")
        status,rows=fetch_history(token)
        if status!=200:
            raise ValueError("Convoke history failed: HTTP %s. Sign in with an email code to renew automatically."%status)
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

OTP_STATE="/data/convoke-otp.json"

def otp_state():
    try:
        with open(OTP_STATE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def save_otp(data):
    fd,tmp=tempfile.mkstemp(prefix=".convoke-otp-",dir="/data")
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(data,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,OTP_STATE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def otp_request(path, payload):
    try:
        r=requests.post(AUTH+path,json=payload,headers={
            "Accept":"application/json","User-Agent":"Mozilla/5.0",
            "Origin":AUTH,"Referer":AUTH+"/en/login"
        },timeout=20,allow_redirects=False)
    except requests.RequestException:
        raise ValueError("Convoke sign-in network request failed. Check your connection.") from None
    if r.status_code==429:
        raise ValueError("Convoke is rate limiting sign-in. Wait before trying again.")
    if not 200<=r.status_code<300:
        raise ValueError("Convoke sign-in rejected (HTTP %s). Check your email or request a fresh code."%r.status_code)
    return r

def send_otp(email):
    email=email.strip()
    if len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):
        raise ValueError("Enter a valid email address.")
    with lock():
        pending=otp_state()
        if time.time()-pending.get("sent",0)<60:
            raise ValueError("Wait at least 60 seconds before requesting another code.")
        # Record the attempt before the network call to avoid repeated sends.
        save_otp({"email":email,"sent":time.time(),"attempts":0,"ready":False})
        otp_request("/api/auth/email-otp/send-verification-otp",{"email":email,"type":"sign-in"})
        save_otp({"email":email,"sent":time.time(),"attempts":0,"ready":True})

def verify_otp(code):
    code=code.strip()
    if not re.fullmatch(r"[0-9]{6}",code):
        raise ValueError("Enter the six-digit code from Convoke.")
    with lock():
        pending=otp_state()
        if not pending.get("ready") or time.time()-pending.get("sent",0)>600:
            raise ValueError("Request a new email code first.")
        if pending.get("attempts",0)>=5:
            raise ValueError("Too many attempts. Request a new code.")
        pending["attempts"]=pending.get("attempts",0)+1
        save_otp(pending)
        r=otp_request("/api/auth/sign-in/email-otp",{"email":pending["email"],"otp":code})
        # Prefer the actual signed session cookie; the auth header is not
        # necessarily a match-history JWT. Verify renewal before saving.
        candidates=[c.value for c in r.cookies if c.name==COOKIE and c.domain.lstrip(".") in ("convoke.games","") and c.value]
        header=r.headers.get("set-auth-token","").strip()
        if header.lower().startswith("bearer "):
            header=header[7:].strip()
        if header:
            # Better Auth may return a decoded signed cookie in this header.
            candidates.extend([header,quote(header,safe="%")])
        pending["ready"]=False
        save_otp(pending)
        if not candidates:
            raise ValueError("Sign-in succeeded but Convoke returned no session credential.")
        for candidate in dict.fromkeys(candidates):
            try:
                verified_session(clean(candidate))
                return
            except ValueError:
                continue
        raise ValueError("Email code accepted, but automatic JWT renewal could not be verified. Your previous connection was preserved. Use manual cookie connection or request a new code.")

def otp_pending():
    data=otp_state()
    return {"email":data.get("email",""),"ready":bool(data.get("ready") and time.time()-data.get("sent",0)<=600 and data.get("attempts",0)<5)}

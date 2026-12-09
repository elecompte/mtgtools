"""Opt-in, manually approved Convoke history synchronization."""
import os
import hmac
import uuid
import sqlite3
import datetime
import collections
import re
import fcntl
import requests
from convoke_auth import history as convoke_history, connect as convoke_connect, auth_status, send_otp, verify_otp, otp_pending
from flask import Blueprint, render_template, request, abort, make_response, redirect, url_for, jsonify

game_sync = Blueprint("game_sync", __name__, url_prefix="/game-sync")
BASE = "https://www.api.mythictrack.com"

def need(ok, message):
    if not ok:
        raise ValueError(message)

def norm(value):
    return " ".join((value or "").casefold().split())

def stamp(value):
    if not value:
        return None
    result = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return result.replace(tzinfo=datetime.timezone.utc) if result.tzinfo is None else result.astimezone(datetime.timezone.utc)

def configured():
    return all(os.getenv(k) for k in ("GAME_SYNC_ACCESS_KEY", "MYTHIC_USERNAME", "MYTHIC_PASSWORD", "CONVOKE_USER_ID"))

def guard():
    if not configured():
        abort(503, "Game Sync is not configured. See GAME_SYNC.md.")
    auth = request.authorization
    if not auth or not hmac.compare_digest(auth.username or "", "sync") or not hmac.compare_digest(auth.password or "", os.environ["GAME_SYNC_ACCESS_KEY"]):
        return make_response("Game Sync authentication required", 401, {"WWW-Authenticate": 'Basic realm="Game Sync"', "Cache-Control": "no-store"})
    if request.method == "POST":
        # Reject cross-site form submissions, even with cached Basic credentials.
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            abort(403)
        origin = request.headers.get("Origin")
        if not origin or origin.rstrip("/") != request.host_url.rstrip("/"):
            # Explicit override for TLS-terminating reverse proxies.
            if not origin or origin.rstrip("/") != os.getenv("GAME_SYNC_ORIGIN", "").rstrip("/"):
                abort(403)

@game_sync.before_request
def protect():
    return guard()

@game_sync.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers.pop("Access-Control-Allow-Origin", None)
    response.headers.pop("Access-Control-Allow-Credentials", None)
    return response

def db_open():
    db = sqlite3.connect("/data/game-sync.sqlite3", timeout=5, isolation_level=None)
    db.execute("CREATE TABLE IF NOT EXISTS ledger (match_id TEXT PRIMARY KEY, phase TEXT NOT NULL, game_id TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS mappings (convoke_id TEXT PRIMARY KEY, mythic_id TEXT, phase TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS sync_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS reconciliation (match_id TEXT PRIMARY KEY, imported_id TEXT NOT NULL, native_id TEXT NOT NULL, phase TEXT NOT NULL)")
    return db

class Mythic:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"Origin": "https://www.mythictrack.com", "Accept": "application/json", "User-Agent": "MTGTools/1.0"})
        self.call("/api/auth/login", {"username": os.environ["MYTHIC_USERNAME"], "password": os.environ["MYTHIC_PASSWORD"]}, empty=True)

    def call(self, path, body=None, empty=False, params=None):
        response = self.session.request("GET" if body is None else "POST", BASE + path, json=body, params=params, timeout=30, allow_redirects=False)
        need(200 <= response.status_code < 300, "Mythic Track request failed: HTTP %s (%s)" % (response.status_code, path.split("?")[0]))
        if empty:
            return None
        return response.json()

    def history(self, matches):
        # Query both unfiltered and relevant calendar dates; include pending games.
        games = {}
        queries = [{}]
        dates = [stamp(m.get("endedAt")) for m in matches if m.get("endedAt")]
        if dates:
            queries.append({"minDate": (min(dates)-datetime.timedelta(days=1)).isoformat(), "maxDate": (max(dates)+datetime.timedelta(days=1)).isoformat()})
        for criteria in queries:
            result = self.call("/api/games/get", criteria)
            need(isinstance(result, list), "Unexpected Mythic history")
            games.update({g["id"]: g for g in result})
        pending = self.call("/api/games/pending")
        need(isinstance(pending, list), "Unexpected pending history")
        games.update({g["id"]: g for g in pending})
        return list(games.values())

def source():
    return convoke_history()

def combined_name(p):
    a, b = p.get("commanderName"), p.get("secondaryCommanderName")
    return " || ".join(sorted([a,b]))+" (Partners)" if a and b else a

def grace_hours(db):
    row = db.execute("SELECT value FROM sync_settings WHERE key='grace_hours'").fetchone()
    return int(row[0]) if row else 24

def historical_account_ids(db):
    row = db.execute("SELECT value FROM sync_settings WHERE key='historical_account_ids'").fetchone()
    return set(row[0].split()) if row else set()

def own_account_ids(db):
    return historical_account_ids(db) | {str(os.environ["CONVOKE_USER_ID"])}

def marked(g, mid):
    return ("Convoke match "+mid) in " ".join(str(g.get(k) or "") for k in ("name","notes"))

def native_tag(g):
    tags = g.get("tags") or []
    return any(isinstance(t,str) and t.strip().lstrip("#").casefold()=="convokedatastore" for t in tags)

def signature(m,g):
    # Match independent attributes, not merely the tag or a similar player name.
    if g.get("gameStatus")!=3 or g.get("platform")!=8:
        return False
    if not m.get("endedAt") or not g.get("createdOn"):
        return False
    if g.get("gameTimeInMinutes")!=m.get("durationMinutes") or g.get("totalTurns")!=m.get("endedOnTurn"):
        return False
    if abs((stamp(g["createdOn"])-stamp(m["endedAt"])).total_seconds())>900:
        return False
    players=m.get("players") or []
    winners=m.get("winnerIds") or []
    if len(winners)!=1:
        return False
    expected=collections.Counter(norm(combined_name(p)) for p in players)
    actual=collections.Counter(norm((p.get("commander") or {}).get("name")) for p in g.get("players",[]))
    win_expected=[norm(combined_name(p)) for p in players if str(p.get("id"))==str(winners[0])]
    win_actual=[norm((p.get("commander") or {}).get("name")) for p in g.get("players",[]) if p.get("isWinner")]
    return bool(players) and expected==actual and len(win_expected)==1 and win_expected==win_actual

def duplicate_pair(m,games,db):
    mid=m.get("matchId")
    local=db.execute("SELECT phase,game_id FROM ledger WHERE match_id=?",(mid,)).fetchone()
    imports=[g for g in games if marked(g,mid) or (local and local[0]=="verified" and local[1]==g["id"])]
    natives=[g for g in games if not marked(g,mid) and native_tag(g) and signature(m,g) and g["id"] not in {i["id"] for i in imports}]
    # A native link may point to a different user's copy; never use it alone.
    if len(imports)==1 and len(natives)==1 and signature(m,imports[0]):
        return imports[0],natives[0]
    return None

def classification(m, games, db, override=False):
    mid = m.get("matchId")
    if not mid:
        return "Ineligible", None
    reconciled=db.execute("SELECT phase,native_id FROM reconciliation WHERE match_id=?",(mid,)).fetchone()
    if reconciled:
        if reconciled[0]=="verified" and any(g["id"]==reconciled[1] for g in games):
            return "Reconciled", reconciled[1]
        return "Reconciliation needs review", reconciled[1]
    pair=duplicate_pair(m,games,db)
    if pair:
        return "Duplicate detected",pair[0]["id"]
    local = db.execute("SELECT phase,game_id FROM ledger WHERE match_id=?", (mid,)).fetchone()
    if local:
        if local[0]=="verified" and not any(g["id"]==local[1] for g in games):
            return "Imported record not found — review",local[1]
        if local[0]=="verified" and any(t.get("integrationId")=="mythicTrack" for t in m.get("trackingSources") or []):
            return "Imported — native tracking reported",local[1]
        return ("Imported" if local[0]=="verified" else "Interrupted — reconcile"), local[1]
    for g in games:
        if mid in " ".join(str(g.get(k) or "") for k in ("name","notes","tags")):
            return ("Existing import" if g.get("gameStatus")==3 else "Interrupted — reconcile"), g["id"]
    for t in m.get("trackingSources") or []:
        if t.get("integrationId") == "mythicTrack":
            return "Natively tracked", None
    players = m.get("players") or []
    winners = m.get("winnerIds") or []
    if m.get("status")!="completed" or m.get("votingStillOpen") or m.get("endedInDraw") or len(winners)!=1 or sum(str(p.get("id"))==str(winners[0]) for p in players)!=1:
        return "Ineligible", None
    identities = own_account_ids(db)
    if m.get("format")!="commander" or not 3<=len(players)<=4 or len({p.get("id") for p in players})!=len(players) or any(not p.get("id") or not p.get("commanderName") for p in players) or sum(str(p.get("id")) in identities for p in players)!=1 or not m.get("endedAt") or not m.get("startedAt") or not isinstance(m.get("durationMinutes"),int) or m["durationMinutes"]<0 or not isinstance(m.get("endedOnTurn"),int) or m["endedOnTurn"]<1:
        return "Review data", None
    if any(native_tag(g) and signature(m,g) for g in games):
        return "Natively tracked",next(g["id"] for g in games if native_tag(g) and signature(m,g))
    cs = collections.Counter(norm(combined_name(p)) for p in players)
    for g in games:
        ms = collections.Counter(norm((p.get("commander") or {}).get("name")) for p in g.get("players",[]))
        t = stamp(g.get("createdOn"))
        near = t and min(abs((t-stamp(m["endedAt"])).total_seconds()),abs((t-stamp(m["startedAt"])).total_seconds()))<=900
        if cs==ms or near:
            return "Possible duplicate — review", g["id"]
    if not override and datetime.datetime.now(datetime.timezone.utc)-stamp(m["endedAt"]) < datetime.timedelta(hours=grace_hours(db)):
        return "Awaiting sync",None
    return "Ready for review", None

def card(api, name):
    found = api.call("/api/decks/cardSearch", params={"name":name})
    exact = [x for x in found if norm(x.get("name"))==norm(name)]
    need(len(exact)==1 and exact[0].get("scryfallId") and exact[0].get("imageUri"), "Commander lookup ambiguous or missing: "+name)
    c=exact[0]
    return {**{k:c.get(k) for k in ("name","scryfallId","imageUri","cmc","edhrecRank")}, "colors":c.get("colors") or [], "relatedUris":c.get("relatedUris") or {}}

def commander(api,p):
    a=card(api,p["commanderName"])
    if p.get("secondaryCommanderName"):
        b=card(api,p["secondaryCommanderName"])
        return {"name":combined_name(p), "colors":[c for c in "WUBRG" if c in set(a["colors"]+b["colors"])], "imageUri":a["imageUri"], "imageUriPartner":b["imageUri"], "relatedUris":a["relatedUris"], "scryfallId":None,"edhrecRank":None,"cmc":None}
    a["colors"]=[c for c in "WUBRG" if c in a["colors"]]
    return a

def mapping_plan(api,m,db):
    identities = own_account_ids(db)
    need(sum(str(p.get("id")) in identities for p in m["players"]) == 1,
         "Exactly one of your Convoke accounts must be in the game")
    existing=api.call("/api/players/get")
    need(isinstance(existing,list),"Unexpected player list")
    own=[p for p in existing if p.get("isYou")]
    need(len(own)==1,"Cannot uniquely identify your Mythic account")
    details={str(p["id"]):p.get("name") for p in m.get("participantDetails",[])}
    plan=[]
    for p in m["players"]:
        cid=str(p["id"])
        name=details.get(cid) or p["name"]
        if cid in identities:
            candidates=own
        else:
            saved=db.execute("SELECT mythic_id,phase FROM mappings WHERE convoke_id=?",(cid,)).fetchone()
            if saved:
                need(saved[1]=="resolved","Previous player creation unresolved; reconcile first")
                candidates=[x for x in existing if x.get("id")==saved[0]]
                need(len(candidates)==1,"Saved player mapping missing")
            else:
                candidates=[x for x in existing if str(x.get("convokeUserId"))==cid]
                if not candidates:
                    candidates=[x for x in existing if any(norm(x.get(k)) in {norm(name),norm(p.get("name"))} for k in ("name","username","friendlyName","convokeUsername"))]
            need(len(candidates)<=1,"Ambiguous player: "+name)
            if candidates:
                need(not candidates[0].get("isYou") and str(candidates[0].get("convokeUserId")) in ("None","",cid),"Conflicting player identity: "+name)
        plan.append({"cid":cid,"name":name,"id":candidates[0]["id"] if candidates else None,"target":candidates[0].get("name") if candidates else "Create new player","commander":commander(api,p)})
    ids=[p["id"] for p in plan if p["id"]]
    need(len(ids)==len(set(ids)),"Player mapping collision")
    return plan

def render(**context):
    with db_open() as db:
        context.setdefault("grace",grace_hours(db))
        context.setdefault("historical_ids", sorted(historical_account_ids(db)))
        context.setdefault("own_ids", own_account_ids(db))
    context.setdefault("current_account_id", os.environ["CONVOKE_USER_ID"])
    context.setdefault("convoke_auth", auth_status())
    context.setdefault("otp", otp_pending())
    return render_template("game_sync.html", **context)

@game_sync.get("")
def home():
    return render(rows=None)

@game_sync.post("/check")
def check():
    try:
        matches=source()
        api=Mythic()
        games=api.history(matches)
        with db_open() as db:
            rows=[]
            for m in matches:
                status,gid=classification(m,games,db)
                pair=duplicate_pair(m,games,db) if status=="Duplicate detected" else None
                rows.append({"match":m,"status":status,"gid":gid,"pair":pair})
            ledger=db.execute("SELECT match_id,phase,game_id FROM ledger ORDER BY rowid DESC").fetchall()
        return render(rows=rows, count=len(games), ledger=ledger)
    except Exception as e:
        return render(error=str(e), rows=None),400

def select_match(mid):
    mid=str(uuid.UUID(mid))
    records=source()
    matches=[m for m in records if m.get("matchId")==mid]
    need(len(matches)==1,"Match missing or ambiguous")
    return matches[0]

def json_requested():
    return request.accept_mimetypes.best == "application/json"

@game_sync.post("/review")
def review():
    try:
        m=select_match(request.form["match_id"])
        api=Mythic()
        with db_open() as db:
            override=request.form.get("override")=="yes"
            need(classification(m,api.history([m]),db,override)[0]=="Ready for review","Match is no longer eligible")
            plan=mapping_plan(api,m,db)
        if json_requested():
            return jsonify(match={key: m.get(key) for key in
                           ("matchId", "roomName", "endedAt", "durationMinutes", "endedOnTurn")}, plan=plan)
        return render(match=m,plan=plan,rows=None,override=override)
    except Exception as e:
        if json_requested():
            return jsonify(error=str(e)),400
        return render(error=str(e),rows=None),400

@game_sync.post("/import")
def apply_import():
    try:
        need(request.form.get("confirm")=="yes","Confirm player mappings and turn order")
        with open("/data/game-sync.lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with db_open() as db:
                m=select_match(request.form["match_id"])
                api=Mythic()
                override=request.form.get("override")=="yes" and request.form.get("override_confirm")=="yes"
                need(classification(m,api.history([m]),db,override)[0]=="Ready for review","Match is no longer eligible")
                plan=mapping_plan(api,m,db)
                order=request.form.getlist("order")
                need(len(order)==len(plan) and set(order)=={p["cid"] for p in plan},"Invalid turn order")
                # Verify exact identity choices shown in the review have not changed.
                for p in plan:
                    need(request.form.get("mapping_"+p["cid"])==(p["id"] or "new"),"Player mapping changed; review again")
                byid={p["cid"]:p for p in plan}
                ordered=[byid[c] for c in order]
                for p in ordered:
                    if not p["id"]:
                        db.execute("INSERT INTO mappings VALUES (?,NULL,'creating')",(p["cid"],))
                        api.call("/api/players/create",{"name":p["name"],"convokeUsername":p["name"],"convokeUserId":p["cid"],"isRandom":False},empty=True)
                        found=[x for x in api.call("/api/players/get") if not x.get("isYou") and (str(x.get("convokeUserId"))==p["cid"] or norm(x.get("name"))==norm(p["name"]))]
                        need(len(found)==1,"Created player unresolved; do not retry")
                        p["id"]=found[0]["id"]
                        db.execute("UPDATE mappings SET mythic_id=?,phase='resolved' WHERE convoke_id=?",(p["id"],p["cid"]))
                    else:
                        db.execute("INSERT OR IGNORE INTO mappings VALUES (?,?,'resolved')",(p["cid"],p["id"]))
                need(len({p["id"] for p in ordered})==len(ordered),"Player mapping collision")
                m=select_match(m["matchId"])
                need(classification(m,api.history([m]),db,override)[0]=="Ready for review","New duplicate detected or grace period active")
                mid=m["matchId"]
                marker="Convoke match "+mid
                players=[{"playerId":p["id"],"turnOrder":i,"mulligans":None,"commander":p["commander"]} for i,p in enumerate(ordered,1)]
                payload={"name":str(m.get("roomName") or "Convoke")+" | "+marker,"gameType":1,"gamePlatform":8,"gameBracket":None,"createdOn":m["endedAt"],"isPublic":False,"players":players}
                db.execute("INSERT INTO ledger VALUES (?,'creating',NULL)",(mid,))
                gid=str(uuid.UUID(str(api.call("/api/games/create",payload))))
                db.execute("UPDATE ledger SET phase='created',game_id=? WHERE match_id=?",(gid,mid))
                update={"id":gid,"players":players,"gameTimeInMinutes":m["durationMinutes"],"totalTurns":m["endedOnTurn"],"gameWasDraw":False,"turnLogs":[],"keyCards":[],"customStatsUpdateModel":[]}
                api.call("/api/games/saveGameTime",update,empty=True)
                db.execute("UPDATE ledger SET phase='time-saved' WHERE match_id=?",(mid,))
                winner=byid[str(m["winnerIds"][0])]["id"]
                update.update(winner=winner,winCondition=99,notes=marker,tags=["Convoke","GameSync"],isPublic=False)
                api.call("/api/games/savePostGame",update,empty=True)
                db.execute("UPDATE ledger SET phase='results-saved' WHERE match_id=?",(mid,))
                g=api.call("/api/games/get/"+gid)
                actual={(p.get("player") or {}).get("id"):(p.get("turnOrder"),norm((p.get("commander") or {}).get("name"))) for p in g.get("players",[])}
                expected={p["playerId"]:(p["turnOrder"],norm(p["commander"]["name"])) for p in players}
                need(g.get("gameStatus")==3 and g.get("platform")==8 and g.get("gameType")==1 and g.get("gameTimeInMinutes")==m["durationMinutes"] and g.get("totalTurns")==m["endedOnTurn"] and g.get("isPublic") is False and actual==expected and [(p.get("player") or {}).get("id") for p in g.get("players",[]) if p.get("isWinner")]==[winner] and abs((stamp(g["createdOn"])-stamp(m["endedAt"])).total_seconds())<2,"Game created but verification failed; reconcile ledger before retry")
                db.execute("UPDATE ledger SET phase='verified' WHERE match_id=?",(mid,))
                if json_requested():
                    return jsonify(success=gid, mappings={p["cid"]: p["id"] for p in ordered})
                return render(success=gid,rows=None)
    except Exception as e:
        message = str(e)+" — If any writes were attempted, inspect the ledger before retrying."
        if json_requested():
            return jsonify(error=message),400
        return render(error=message,rows=None),400

@game_sync.post("/settings")
def settings():
    try:
        hours=int(request.form["grace_hours"])
        need(0<=hours<=168,"Choose a grace period between 0 and 168 hours")
        aliases = None
        if "historical_account_ids" in request.form:
            values = request.form["historical_account_ids"]
            need(len(values)<=2000,"Historical account list is too long")
            aliases = set(re.split(r"[\s,]+", values.strip())) - {""}
            need(len(aliases)<=20 and all(re.fullmatch(r"[1-9][0-9]{0,19}", cid) for cid in aliases),
                 "Enter up to 20 positive numeric Convoke account IDs, separated by commas or new lines")
            aliases.discard(str(os.environ["CONVOKE_USER_ID"]))
        with db_open() as db:
            db.execute("INSERT OR REPLACE INTO sync_settings VALUES ('grace_hours',?)",(str(hours),))
            if aliases is not None:
                db.execute("INSERT OR REPLACE INTO sync_settings VALUES ('historical_account_ids',?)",(" ".join(sorted(aliases)),))
        return render(rows=None,message="Settings saved. Use Check Now to refresh game eligibility.")
    except Exception as e:
        return render(rows=None,error=str(e)),400

@game_sync.post("/reconcile")
def reconcile():
    try:
        need(request.form.get("confirm")=="yes","Confirm the two records before deleting")
        with open("/data/game-sync.lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with db_open() as db:
                m=select_match(request.form["match_id"])
                mid=m["matchId"]
                need(not db.execute("SELECT 1 FROM reconciliation WHERE match_id=?",(mid,)).fetchone(),"Prior reconciliation exists; inspect ledger before retrying")
                api=Mythic()
                pair=duplicate_pair(m,api.history([m]),db)
                need(pair is not None,"Duplicate pair no longer uniquely verified")
                imported,native=pair
                iid=str(uuid.UUID(imported["id"]))
                nid=str(uuid.UUID(native["id"]))
                need(iid==request.form.get("imported_id") and nid==request.form.get("native_id") and iid!=nid,"Pair changed; review again")
                imported=api.call("/api/games/get/"+iid)
                native=api.call("/api/games/get/"+nid)
                need(marked(imported,mid) and not native_tag(imported) and imported.get("isGameOwner") is True and native_tag(native) and not marked(native,mid) and signature(m,imported) and signature(m,native),"Ownership, marker or native record verification failed")
                db.execute("INSERT INTO reconciliation VALUES (?,?,?,'deleting')",(mid,iid,nid))
                api.call("/api/games/delete",{"id":iid},empty=True)
                # Verify deletion via explicit status, not merely a paginated history omission.
                response=api.session.get(BASE+"/api/games/get/"+iid,timeout=30,allow_redirects=False)
                need(response.status_code in (404,410),"Deletion not independently verified; inspect both games before retrying")
                kept=api.call("/api/games/get/"+nid)
                need(native_tag(kept) and signature(m,kept),"Native record not verified after deletion")
                db.execute("UPDATE reconciliation SET phase='verified' WHERE match_id=?",(mid,))
                db.execute("INSERT OR REPLACE INTO ledger VALUES (?,'reconciled',?)",(mid,nid))
                return render(rows=None,message="Duplicate removed; native record preserved.",native_id=nid)
    except Exception as e:
        return render(rows=None,error=str(e)+" — Do not retry an interrupted deletion without checking both records."),400

@game_sync.post("/connect")
def connect_convoke():
    try:
        convoke_connect(request.form.get("session_cookie",""))
        return render(rows=None,message="Convoke session connected. Fresh JWT and history verified.")
    except Exception as e:
        return render(rows=None,error=str(e)),400


@game_sync.get("/sign-in")
def email_signin():
    return render(rows=None,show_signin=True)

@game_sync.post("/sign-in/send")
def email_send():
    try:
        send_otp(request.form.get("email",""))
        return render(rows=None,show_signin=True,message="Check your email for the Convoke verification code.")
    except ValueError as e:
        return render(rows=None,show_signin=True,error=str(e)),400

@game_sync.post("/sign-in/verify")
def email_verify():
    try:
        verify_otp(request.form.get("otp",""))
        return render(rows=None,message="Convoke signed in. Session saved and game history verified.")
    except ValueError as e:
        return render(rows=None,show_signin=True,error=str(e)),400

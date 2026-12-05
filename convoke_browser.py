"""Short-lived, owner-controlled remote Convoke login browser.

Only the authenticated Game Sync routes can operate this browser. No CDP or
VNC port is exposed. Browser state is ephemeral; only the verified Convoke
session is saved by convoke_auth.
"""
import io
import os
import queue
import secrets
import threading
import time
from urllib.parse import urlsplit
from convoke_auth import COOKIE, connect

WIDTH, HEIGHT = 1024, 768
LIFETIME = 15 * 60
IDLE = 120
_mutex = threading.Lock()
_active = None

def allowed(url):
    try:
        p = urlsplit(url)
        return (p.scheme == "https" and p.hostname is not None
                and (p.hostname == "convoke.games" or p.hostname.endswith(".convoke.games"))
                and not p.username and not p.password and p.port in (None,443))
    except ValueError:
        return False

def valid_link(url):
    return len(url)<=8192 and allowed(url)

class Login:
    def __init__(self):
        self.id = secrets.token_urlsafe(24)
        self.commands = queue.Queue(maxsize=3)
        self.done = threading.Event()
        self.result = "starting"
        self.thread = threading.Thread(target=self.run,daemon=True)
        self.thread.start()

    def run(self):
        from playwright.sync_api import sync_playwright
        start = last = time.monotonic()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
                try:
                    context = browser.new_context(viewport={"width":WIDTH,"height":HEIGHT},accept_downloads=False,service_workers="block")
                    context.route("**/*",lambda route: route.continue_() if allowed(route.request.url) else route.abort())
                    # Block cross-origin popups and downloads; magic link opens in the main page.
                    page = context.new_page()
                    context.on("page",lambda extra: extra.close() if extra!=page else None)
                    page.set_default_timeout(10000)
                    page.goto("https://convoke.games/",wait_until="domcontentloaded",timeout=25000)
                    self.result = "ready"
                    while time.monotonic()-start<LIFETIME and time.monotonic()-last<IDLE:
                        try:
                            action,data,reply = self.commands.get(timeout=1)
                        except queue.Empty:
                            continue
                        last=time.monotonic()
                        try:
                            if action=="cancel":
                                self.result="cancelled"
                                reply.put({"state":self.result})
                                return
                            if action=="frame":
                                reply.put({"state":"ready","image":page.screenshot(type="jpeg",quality=75,timeout=10000)})
                                continue
                            if action=="click":
                                x,y=float(data["x"]),float(data["y"])
                                if not (0<=x<WIDTH and 0<=y<HEIGHT):
                                    raise ValueError("Invalid click")
                                page.mouse.click(x,y)
                            elif action=="type":
                                text=data.get("text","")
                                if not isinstance(text,str) or len(text)>1024:
                                    raise ValueError("Invalid text")
                                page.keyboard.insert_text(text)
                            elif action=="key":
                                key=data.get("key")
                                if key not in ("Enter","Tab","Shift+Tab","Backspace","Escape","ArrowUp","ArrowDown","Home","End","Control+a"):
                                    raise ValueError("Unsupported key")
                                page.keyboard.press(key)
                            elif action=="scroll":
                                dy=max(-1200,min(1200,int(data.get("dy",0))))
                                page.mouse.wheel(0,dy)
                            elif action=="link":
                                url=data.get("url","").strip()
                                if not valid_link(url):
                                    raise ValueError("Use an HTTPS sign-in link on convoke.games only")
                                page.goto(url,wait_until="domcontentloaded",timeout=25000)
                            elif action!="finish":
                                raise ValueError("Unsupported browser action")
                            if action=="finish":
                                cookies=[c for c in context.cookies("https://convoke.games/api/auth/token") if c["name"]==COOKIE]
                                if len(cookies)!=1:
                                    reply.put({"state":"ready","message":"Sign in to Convoke first, then try Finish sign-in."})
                                    continue
                                try:
                                    connect(cookies[0]["value"])
                                except Exception:
                                    reply.put({"state":"ready","message":"Session verification failed. Complete sign-in or use the manual connection fallback."})
                                    continue
                                self.result="connected"
                                reply.put({"state":self.result})
                                return
                            reply.put({"state":"ready"})
                        except Exception:
                            # Never expose browser exceptions: they may contain magic-link URLs.
                            reply.put({"state":"ready","message":"Browser action failed. Try again or use manual connection."})
                    self.result="expired"
                finally:
                    browser.close()
        except Exception:
            self.result="unavailable"
        finally:
            self.done.set()

    def call(self,action,data):
        if self.done.is_set() or self.result!="ready":
            return {"state":self.result}
        reply=queue.Queue(maxsize=1)
        try:
            self.commands.put_nowait((action,data,reply))
        except queue.Full:
            return {"state":"ready","message":"Browser busy; try again."}
        try:
            return reply.get(timeout=60)
        except queue.Empty:
            return {"state":self.result,"message":"Browser request timed out."}

def start():
    global _active
    with _mutex:
        if _active and not _active.done.is_set():
            raise ValueError("A sign-in window is already open. Close it or wait for it to expire.")
        _active=Login()
        return _active.id

def operate(login_id,action,data):
    with _mutex:
        login=_active
        if not login or not secrets.compare_digest(login.id,login_id):
            return {"state":"expired"}
    return login.call(action,data)

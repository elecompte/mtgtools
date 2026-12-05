# Game Sync

Manual, opt-in synchronization of completed Commander games with one winner. No Convoke writes. The existing /data volume stores a SQLite ledger and player mappings. Do not delete the ledger after a failed import. A creating or interrupted entry requires manual reconciliation. A fresh comparison also recognizes original match UUID markers in Mythic Track.

Set these environment variables **only on the web service**, not in the public repository:
- GAME_SYNC_ACCESS_KEY: a strong unique password for the Game Sync page (Basic auth username sync).
- CONVOKE_SESSION_COOKIE: optional initial session cookie value; alternatively connect through the Game Sync page.
- CONVOKE_TOKEN: optional legacy bearer token fallback when no session is configured.
- MYTHIC_USERNAME and MYTHIC_PASSWORD: your own Mythic Track credentials.
- CONVOKE_USER_ID: your Convoke numeric user ID.
- GAME_SYNC_ORIGIN: optional exact HTTPS origin of MTG Tools when behind a reverse proxy.

Use HTTPS or a trusted private network. Do not expose this feature or its credentials publicly. Restart the web container after updating environment variables. No credentials are stored in the ledger. No scheduled or automatic imports. Session mode obtains a fresh JWT for each history check. If Convoke revokes or expires the underlying session, reconnect manually. History completeness is not guaranteed; similar games are blocked for review rather than imported. Partner commander formatting mirrors the observed frontend but has not been live-tested. Opponent name mappings and turn order require explicit approval for every game. No automatic retries of ambiguous remote mutations.

The prior standalone import is recognized by its match UUID marker; no ledger migration is necessary for that verified game. Keep the old ledger for recovery evidence.

## Grace period and late native imports
The Game Sync settings panel stores a 24-hour default grace period in SQLite (0–168 hours). Early imports require an explicit override. Every Check Now compares the currently returned history for late duplicates, including marked imports made before this update. A native candidate must have the ConvokeDataStore tag, matching commander lineup and winning commander, duration, turns and a timestamp within 15 minutes of the source end. This is a conservative heuristic, not proof of provenance. Open both records before approving deletion. The backend rechecks the pair, ownership, import marker and native tag before calling delete on the imported record only. Interrupted or unverified deletions are blocked from retry by a persistent reconciliation ledger. No automatic deletion. No scheduled checks yet; history coverage and deletion response behavior remain unverified.

## Convoke connection
Use HTTPS or a trusted private connection. In Game Sync, open Convoke connection and paste the exact encoded value of the session cookie, not the name or entire header. The app verifies a fresh JWT and history before saving the session in /data/convoke-session.json (mode 0600); protect this file and backups as credentials. A saved session takes precedence over environment configuration. Reconnect through the UI to replace it. No session or JWT is included in the rendered page. The app does not schedule keepalive requests; rolling session expiration is not verified. A failed session does not silently switch accounts using a fallback token.

## Integrated sign-in browser
Click Sign in to Convoke in the connection panel. The protected remote browser opens in a new tab and displays the official Convoke site. Click its input field, enter email using the Type control, and request a sign-in link. Copy the emailed link address (do not open it first), paste it into the remote browser's link field, and select Open link. Once the official page is signed in, click Finish sign-in. The existing session verification code checks JWT and history before saving the cookie. The ephemeral browser closes after successful verification or cancellation, two minutes of no requests, or fifteen minutes total. Only Convoke HTTPS domains are allowed; external login providers or tracking-wrapped links may not work. Manual cookie connection remains available. No remote debugging or VNC port is exposed. The Playwright base image is larger than the old Python image; keep the app private and use HTTPS. Chromium runs in a container without its normal sandbox by default, so do not expose the browser to untrusted users. This implementation has not yet been live-tested against Convoke's email flow.

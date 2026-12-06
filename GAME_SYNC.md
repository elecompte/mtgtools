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

## Historical accounts
Keep CONVOKE_USER_ID set to your current account. In Game Sync Settings, add numeric IDs for accounts you previously owned (comma or newline separated), save, then Check Now. For a Review data game, expand Check account IDs to find the ID beside your old username. These IDs are stored in the existing SQLite settings and map to your one existing Mythic Track self player, rather than creating a second identity. No username-based ownership matching is used. Games containing more than one configured self account remain blocked as ambiguous. Removing an alias stops future imports for it without changing earlier imports or deleting their ledger entries.

This enables backfilling games already returned by the connected Convoke history; it does not fetch another account's private history or merge login sessions. The same duplicate checks, grace period, turn-order and identity review, and explicit import approval still apply. No game is imported merely by saving an account ID.

## Import all eligible
After Check Now, choose Import all eligible to prepare a batch from games marked Ready for review, regardless of the display filter. Expand each game to verify its player mappings and correct its turn order, then confirm the batch once. Preview failures are excluded. Awaiting-sync games, missing data, duplicate candidates, and interrupted ledger records are not included; the batch does not override the grace period.

Keep the page open while the batch runs. Each game uses the same locked, revalidated import endpoint and verification ledger as an individual import. Confirmed player records created earlier in the batch are reused in later games. Any import error or lost connection stops the remaining queue without automatic retries; completed games remain imported. Check Now and inspect the ledger before starting another batch. Refreshing or closing the page does not roll back an in-flight import. History completeness is still limited to what the connected Convoke history returns.

## Grace period and late native imports
The Game Sync settings panel stores a 24-hour default grace period in SQLite (0–168 hours). Early imports require an explicit override. Every Check Now compares the currently returned history for late duplicates, including marked imports made before this update. A native candidate must have the ConvokeDataStore tag, matching commander lineup and winning commander, duration, turns and a timestamp within 15 minutes of the source end. This is a conservative heuristic, not proof of provenance. Open both records before approving deletion. The backend rechecks the pair, ownership, import marker and native tag before calling delete on the imported record only. Interrupted or unverified deletions are blocked from retry by a persistent reconciliation ledger. No automatic deletion. No scheduled checks yet; history coverage and deletion response behavior remain unverified.

## Convoke connection
Use HTTPS or a trusted private connection. In Game Sync, open Convoke connection and paste the exact encoded value of the session cookie, not the name or entire header. The app verifies a fresh JWT and history before saving the session in /data/convoke-session.json (mode 0600); protect this file and backups as credentials. A saved session takes precedence over environment configuration. Reconnect through the UI to replace it. No session or JWT is included in the rendered page. The app does not schedule keepalive requests; rolling session expiration is not verified. A failed session does not silently switch accounts using a fallback token.

## Email verification sign-in
In Game Sync, expand Convoke connection, enter your Convoke account email, request a sign-in code, then submit the six-digit code from your email. MTGTools calls the observed email OTP endpoints without browser consent cookies or Chromium. The returned session cookie (preferred) or set-auth-token header is tested against the JWT renewal endpoint and match history before replacing the saved session. OTP codes are not saved; the email, request timestamp and attempt counter are stored in a restricted local file to enforce resend cooldown and attempt limits. Convoke may enforce its own shorter code lifetime and rate limits. No email is requested automatically. The existing manual cookie fallback remains. Use HTTPS and keep /data private. No Playwright dependency or browser routes remain. Live OTP authentication needs testing with your own fresh code.

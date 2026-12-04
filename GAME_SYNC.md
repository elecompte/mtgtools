# Game Sync

Manual, opt-in synchronization of completed Commander games with one winner. No Convoke writes. The existing /data volume stores a SQLite ledger and player mappings. Do not delete the ledger after a failed import. A creating or interrupted entry requires manual reconciliation. A fresh comparison also recognizes original match UUID markers in Mythic Track.

Set these environment variables **only on the web service**, not in the public repository:
- GAME_SYNC_ACCESS_KEY: a strong unique password for the Game Sync page (Basic auth username sync).
- CONVOKE_TOKEN: current bearer token, with or without Bearer prefix.
- MYTHIC_USERNAME and MYTHIC_PASSWORD: your own Mythic Track credentials.
- CONVOKE_USER_ID: your Convoke numeric user ID.
- GAME_SYNC_ORIGIN: optional exact HTTPS origin of MTG Tools when behind a reverse proxy.

Use HTTPS or a trusted private network. Do not expose this feature or its credentials publicly. Restart the web container after updating environment variables. No credentials are stored in the ledger. No scheduled or automatic imports. Expired Convoke tokens must be replaced manually. History completeness is not guaranteed; similar games are blocked for review rather than imported. Partner commander formatting mirrors the observed frontend but has not been live-tested. Opponent name mappings and turn order require explicit approval for every game. No automatic retries of ambiguous remote mutations.

The prior standalone import is recognized by its match UUID marker; no ledger migration is necessary for that verified game. Keep the old ledger for recovery evidence.

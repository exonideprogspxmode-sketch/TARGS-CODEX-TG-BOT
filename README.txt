TARGS CODE v9.2 - Premium Emoji UI + Command Fixes + User Profiles
Developer: TARGS CODE

Core: SQLite (single JSON blob) database, Backup/Restore, Anti-Spam, Category/Search/Pagination,
Coupon, Support Tickets, Leaderboard, Admin Logs, Health Check, Bot Hosting Server, Wallet.

====================================================================
v9.2 - what changed in this pass
====================================================================

1) "/closeticket doesn't work" - FOUND AND FIXED:
   It was never actually reachable. text_handler is registered on
   `filters.TEXT & ~filters.COMMAND`, but Telegram tags any message starting
   with "/" as a command - so the old `text.lower().startswith("/closeticket")`
   check inside text_handler could NEVER run. It's now a real, separately
   registered CommandHandler("closeticket", ...), and replying to a ticket now
   also DMs the reply straight to that user (it used to only show up if they
   reopened "My Tickets" themselves).

2) Unknown/mistyped commands used to get total silence (no handler matched
   them at all - not admin_content_capture, not text_handler, nothing).
   A catch-all now replies pointing to /help.

3) Full "premium" emoji UI, consistently, everywhere:
   Only the very first/top-level menu screen had emoji on its buttons before;
   every admin sub-menu (File/User/Broadcast/Hosting/Settings/Stats, and the
   older inline Admin Panel) was plain text. Every button in every menu now
   carries a matching emoji. This was changed very carefully: the labels are
   matched as literal text in handlers.py, so every single rename was mirrored
   there and then verified with an automated dispatch test (every admin AND
   user menu label was simulated end-to-end to confirm it still routes to a
   real action) before shipping - specifically to avoid creating the exact
   "button does nothing" class of bug this update is fixing elsewhere.
   USE_PREMIUM_EMOJI=0 still turns the <tg-emoji> rendering off everywhere
   from one place if you ever need to.

4) User data is now actually saved, not just a bare id:
   DB["users"] used to be a list of numeric ids and nothing else - no name,
   no @username, no first/last-seen time, anywhere. Every interaction that
   reaches services.gate() (almost all of them) now updates DB["profiles"]
   with name/@username/first_seen/last_seen. This unlocks:
     - Admin can now target ANY user by @username (not only numeric id) in
       Add/Remove/Set Coins, Ban/Unban, User Control, Grant VIP, Grant
       Hosting, and Send Post to User.
     - "User Control" now also shows the person's name/@username, hosted-bot
       count and hosting wallet, not just coins/ban/VIP/referrals.
     - "Export Report (CSV)" now includes name/username/first_seen/last_seen
       columns.

====================================================================
v9.1 - what was actually broken, and what was fixed
====================================================================

1) "I upload a bot and it just doesn't run" - root causes fixed:
   - The Docker launch path used to run `pip install -r requirements.txt`
     straight from the upload, installing EVERY package in it - completely
     bypassing HOST_PIP_ALLOWLIST (which the non-Docker path DID enforce).
     Both paths now install from the same pre-filtered, allowlist-only
     requirements file.
   - Nothing ever re-checked whether a "running" hosted bot was actually
     still alive. A crashed pip install, a bug in the uploaded code, an
     OOM-kill, or an exited container all left the status stuck on
     "running" forever with no way for the owner to find out. A new
     periodic health-check job (HOST_HEALTHCHECK_SECONDS, default 120s)
     now detects this, marks the bot "crashed", and DMs the owner to check
     the Terminal and restart it.
   - Restarting/redeploying THIS bot used to silently orphan every hosted
     bot: old PIDs/containers are gone after a restart, but the DB still
     said "running" and nothing tried to reconcile or relaunch them. On
     startup the bot now checks every "running" record, relaunches it if
     its source folder survived, or tells the owner to re-upload if the
     (ephemeral) disk was wiped.
   - MAX_UPLOAD_MB defaulted to 30, but a plain (non local-Bot-API-server)
     Telegram bot can only DOWNLOAD files up to 20 MB via getFile. A
     20-30MB zip used to pass the size check and then fail to download
     with a confusing error. Clamped to Telegram's real 20MB ceiling, and
     the download is now wrapped so a failure says clearly why.
   - RLIMIT_NPROC was being applied per hosted-bot subprocess, but Linux
     enforces it per real UID, not per process subtree - on a plain
     (non-Docker) host this could eventually throttle THIS bot's own
     ability to spawn threads/processes too. Now off by default
     (HOST_ENABLE_NPROC_LIMIT=1 to opt back in only if you know every
     hosted bot runs as its own OS user, or you're using Docker, where
     --pids-limit handles this instead). CPU-time and memory limits, which
     ARE safely per-process, still always apply.
   - The free-trial grant used to be inferred from "does this user
     currently have more than one hosted-bot record" - deleting/rejecting
     their only bot reset that back to zero, letting the trial be re-rolled
     indefinitely. Trial eligibility is now a permanent per-user flag.

2) "Join verification doesn't work / keeps asking even after I joined" -
   root causes fixed:
   - Adding a channel now VALIDATES it immediately (the bot calls get_chat
     + get_chat_member on itself) and tells the admin right away if the
     bot isn't a member/admin there yet - instead of silently saving a
     channel that will fail every single check forever.
   - A private channel added with ONLY its https://t.me/+invite link (no
     numeric -100... id) used to get that invite-link TEXT saved as the
     "chat_id" itself - not a valid Telegram identifier, so every
     get_chat_member call threw and the channel showed as "not joined"
     forever, even for users who genuinely joined. This is now rejected
     up front with a clear example of the correct format.
   - Reminder (unchanged behaviour, just documented clearly now): the bot
     MUST be added to every force-join channel (ideally as admin) or
     Telegram's API will refuse to answer "is this user a member" at all,
     which this code was already correctly treating as "not joined" - the
     real fix was catching this misconfiguration at Add Channel time
     instead of letting it fail silently forever.
   - The actual per-channel "already joined? don't ask again" logic
     (services.check_joined) was already correct - it re-checks live via
     Telegram on every gate, so once the channel config above is valid,
     an already-joined user is never shown that channel again.

3) Other correctness fixes:
   - /start with a referral link used to credit the referral bonus to
     BOTH users before the ban/maintenance/force-join gate even ran - a
     banned user, or one who never actually joins, still earned (and
     granted) the bonus. The bonus now only applies once the new user
     clears the gate (and verifies, if force-join is on).
   - "Remove Channel" with an out-of-range number used to crash with a
     generic error; it now tells you the valid range.
   - The old inline Admin Panel was missing a "Grant Hosting" button that
     only existed on the newer reply-keyboard User Menu - added for parity.

====================================================================
NEW in v9.1: Telegram Stars (XTR) in-app payments
====================================================================
Telegram's own digital-goods payment rail - no bKash/Nagad/card gateway,
no provider_token, nothing to sign up for. Users can now buy Coins, VIP,
and Hosting time INSTANTLY from inside the bot instead of waiting on a
manual admin DM:
  - "My Coins" -> "Buy Coins with Stars" (packs in config.STAR_COIN_PACKS)
  - "VIP Membership" -> "Buy VIP with Stars" (config.STAR_VIP_PRICE)
  - "Hosting Server" -> "Buy Hosting Plan" -> Stars plans
    (config.STAR_HOSTING_PLANS)
Turn off with STARS_ENABLED=0 if you don't want this. Every Star payment
is logged (DB["star_payments"]) for admin visibility, and an unrecognized
payload still notifies admins rather than silently keeping the Stars
without crediting anything.

====================================================================
Previously shipped (v8.0 / v9.0), unchanged:
====================================================================
- VIP Membership (coins-based subscription): active VIP members skip paying
  coins on every paid file.
- File rating (thumbs up/down), ticket status tracking, CSV export, Grant VIP.
- ADMIN_IDS/BOT_TOKEN fail-fast validation, confirmed Ban/Restore, collision-
  checked file codes, flood-control-aware broadcast, timestamped admin logs,
  real logging module instead of print().
- "TG BOT Hosting": users upload a .zip, it's auto-extracted (zip-slip/zip-
  bomb guarded), the entry file + requirements.txt auto-detected, and it sits
  "pending review" until an admin taps Approve - this safety gate is
  hardcoded on and not configurable from the bot's menus, see hosting.py's
  docstring for why.
- Nested reply-keyboard navigation, non-admin spam cooldown (one warning
  then silence), periodic DB autosave/pruning independent of manual backup.

====================================================================
New environment variables (v9.1, all optional, sensible defaults)
====================================================================
  STARS_ENABLED=1  STAR_VIP_PRICE=150
  HOST_ENABLE_NPROC_LIMIT=0   (read the warning in config.py before =1)
  HOST_HEALTHCHECK_SECONDS=120
  USE_PREMIUM_EMOJI=1  (set 0 to turn off <tg-emoji> rendering everywhere)
  (MAX_UPLOAD_MB is now clamped to 20 - Telegram's own download limit)

Previously documented (v9.0, unchanged):
  ADMIN_USERNAME=yourbot_admin   (Telegram @username, no @ - needed for "Buy Hosting Plan" links)
  FREE_TRIAL_HOURS=3  FREE_MAX_SLOTS=2
  HOST_CPU_SECONDS=3600  HOST_MEMORY_MB=512  HOST_MAX_PROCESSES=64  HOST_MAX_CONCURRENT_BOTS=40
  AUTOSAVE_MINUTES=30  BACKUPS_KEEP=48  BILLING_TICK_SECONDS=60

====================================================================
Setup
====================================================================
Set BOT_TOKEN and ADMIN_IDS as environment variables (do not hardcode them in config.py; do not
use the old placeholder/default IDs). Example:
  export BOT_TOKEN=123456:your-telegram-bot-token
  export ADMIN_IDS=111111111,222222222
  export ADMIN_USERNAME=your_telegram_username
Run: pip install -r requirements.txt && python bot.py

Adding a force-join channel - do this correctly or verification will never pass:
  1. Add this bot to the channel, and make it an ADMIN (not just a member) -
     Telegram's getChatMember call needs this to check other users' status.
  2. Public channel: send "@yourchannel" (the link is generated automatically).
  3. Private channel (join-request): send BOTH its numeric id and the invite
     link together, e.g.: -1001234567890 https://t.me/+AbCdEfGhIj
     (forward any message from the channel to @userinfobot-style bots, or
     check the channel's "Invite Links" -> "Manage" screen in Telegram
     Desktop, to find its numeric id - an invite link alone cannot be turned
     into a chat id by this bot or by anyone else).
  4. Watch the confirmation message after sending a channel - it now tells
     you immediately whether the bot can actually verify members there.

IMPORTANT about the hosting feature - please read:
Running code that a stranger uploaded is inherently risky, even with everything above. The
resource limits and isolated venv are real protections but are NOT a hard security boundary on a
plain Linux host without Docker - that's exactly why admin approval before first run is mandatory
and not a setting you can turn off from the bot's menus. If you want the strongest guarantee,
run this on a host with Docker installed and the daemon running (nothing else to configure - it's
auto-detected) so each hosted bot gets its own container with memory/pids limits. Review what
you're approving; this project will not auto-run unreviewed uploads for you.

IMPORTANT about hosting + ephemeral disks (Heroku/Railway/Render free tiers etc.):
HOSTING_ROOT and DATA_FILE are plain local files/folders. Most managed PaaS free tiers wipe local
disk on every restart/redeploy. If you deploy there, hosted bots and recent data can be lost on a
routine restart - the v9.1 startup-reconciliation code will notice and tell affected owners to
re-upload, but it cannot recover files that are actually gone. For anything you want to survive
restarts reliably, attach a persistent volume (or a real VPS/Docker host) and point HOSTING_ROOT /
DATA_FILE / BACKUPS_DIR at it.

runtime.txt note: the `python-X.Y.Z` format is old Heroku-only syntax and is deprecated on current
Heroku stacks and ignored by most other platforms; if your host supports it, prefer a
`.python-version` file instead (not included here since the right syntax is host-specific).

Known limitations / recommended next steps (not yet done in this update, for your own review):
- The entire bot state is one JSON blob in a single SQLite row. This is simple but will get slow
  and risk corruption as users/files/logs grow; consider migrating to real tables per entity.
- No automated tests are included; the logic above was sanity-checked manually (see your own
  testing before trusting it in production).
- Coins/VIP/Hosting can now be paid for with Telegram Stars OR coins/admin-grant; there's still no
  bKash/Nagad/card gateway wired in if you need real fiat currency.
- Consider webhook mode instead of long polling if you deploy at real scale.
- Consider a Telegram Mini App for "My Hosted Bots" / wallet / terminal log screens instead of
  plain reply-keyboard text menus, for a more "premium" in-app feel.
- Premium emoji (<tg-emoji>) renders as a plain "•" for non-Telegram-Premium viewers by design (the
  inner text of the tag is Telegram's own fallback) - this is expected, not a bug, but consider
  dialing down how many appear per message if you want a lighter look for non-Premium users; set
  USE_PREMIUM_EMOJI=0 to turn it off everywhere at once.

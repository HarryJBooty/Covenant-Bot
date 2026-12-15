# Covenant Bot

Links Discord members to their Roblox accounts, keeps their rank roles, division roles and nickname in
step with the Roblox groups, and records events, progress and medals.

## What's connected

| Part | State |
| --- | --- |
| Verification by code, in the Covenant Verification Centre game | Built. Needs the bot's address and key |
| Rank roles, division roles and nicknames | Built. Checked every 10 minutes |
| Event logging from Discord and from the Rally Bay | Built. The Rally Bay needs the bot's address and key |
| Promotion reviews | Built, switched off until the real requirements are set |
| Changing ranks in the Roblox group | Framework only (`GroupRanker` in `covenant/roblox.py`), switched off |
| Sign in with Roblox | Framework only (`covenant/oauth.py`), nothing uses it |

## Commands

| Who | Commands |
| --- | --- |
| Everyone | `/verify` `/update` `/profile` `/progress` `/leaderboard` `/event recent` `/event view` `/medal list` |
| Officer (17+) | `/event log` `/whois`, and `/update` for other people |
| High Command (19+) | `/event void` `/promotions` `/forcelink` `/unlink` `/medal create, award, revoke, delete` |
| Lead Command (22+) and Discord administrators | `/setup ...` |

## Background checks

Someone who verifies with only the group's basic **Member** role gets nothing until the Inquisition has checked
them. The bot posts a card in the Inquisition's channel with the SpiderEye and xTracker commands to copy; bots
cannot run each other's commands. The reviewer ranks the person in the Roblox group and then presses
**Approve**. If they approve without ranking, the person gets Species Minor III and the card stays amber
until they are ranked. Ranking someone in the group always counts as passing.

## Going live

1. In Discord's developer portal, the bot needs **Server Members Intent**. In the server it needs
   **Manage Roles** and **Manage Nicknames**, and its role must be above every rank and division role.
2. On Railway, give the bot service a public domain and set the variables in `.env.example`.
   `GAME_API_KEY` should be a long random string.
3. Deploy. **The first start deletes the old bot's tables** (`users`, `events`, `event_attendance`, `duels`).
4. Run `/setup status` and work through what it lists. Roles are matched by name; use `/setup rank-role`
   and `/setup division-role` for any it can't match. Then run `/setup shared-roles` to confirm the roles
   shared by several ranks (Covenant, NCO, Officer Corps, Command, High Command).
5. In both Roblox games: allow HTTP requests, and add a secret named `CovenantApiKey` holding the same value
   as `GAME_API_KEY`, limited to the bot's domain.
6. Put the bot's address in `API_URL` (`roblox/verification/src/VerifyServer.server.luau`) and in
   `ApiUrl` (`src/shared/EventLogConfig.luau` in the Rally Bay project), then publish both games.
7. Post the panel with `/setup verify-panel`.
8. `/setup import` links existing members by name, after showing a preview. Officers always verify
   themselves.

## Changing things

- **Promotion requirements:** `covenant/requirements.py`. Set `ACTIVE = True` once the numbers are real.
- **Ranks, nickname prefixes, divisions:** `covenant/ranks.py`.
- **Event types:** `covenant/requirements.py`, and `EventLogConfig.Types` in the Rally Bay.
- **Database:** add a new entry to `MIGRATIONS` in `covenant/db.py`. Never edit one that has been deployed.

## Running the tests

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

The tests start their own temporary Postgres and never touch Discord, Roblox or the real database.

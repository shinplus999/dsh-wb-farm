# dsh-wb-farm

WorkBuddy provider for **DeepSeek Harness** (dsh). Install it and every WorkBuddy model shows up in dsh, backed by a local gateway that manages the account pool, credits and sign-up by itself.

## Features

- **All WorkBuddy models** in the dsh model picker as the `workbuddy` provider — nothing to configure by hand.
- **Local gateway** (bundled Python, no system Python needed) that speaks the WorkBuddy protocol: OAuth, chat, model routing, account pool, proxy slots.
- **Account pool** — sign in with OAuth, import/export JSON, enable/disable, delete, live credits.
- **Auto sign-up** — takes a Gmail, opens your referral link, signs up with Google, sends one chat message with **Max** to activate, then hands the account to the gateway.
- **Free → paid fallback** — a free model degrades to its own paid variant when the free quota is used up on every account. Never jumps to another vendor's model.
- **Rotating proxy** for all outbound traffic, not just sign-up.
- **English (default), Vietnamese, 中文** UI.

## Requirements

| Item | Notes |
|---|---|
| DeepSeek Harness | `0.2.1-rc.1` … `0.2.2-rc.3` |
| Node.js | ≥ 22.13 |
| Chrome | only for auto sign-up |
| Internet | first sign-up installs the Python deps once (~2 min) |

## Install

**From the release** (recommended — the tarball ships the portable Python runtime and the farmer deps, so nothing else is needed):

1. Download `dsh-wb-farm-1.0.0.tgz` from [Releases](https://github.com/shinplus999/dsh-wb-farm/releases).
2. Install it:

```powershell
dsh plugin --profile desktop add "file:$PWD\dsh-wb-farm-1.0.0.tgz"
```

**From source** (needs `engine/python` present, see *Building a tarball* below):

```powershell
npm pack
dsh plugin --profile desktop add "file:$PWD\dsh-wb-farm-1.0.0.tgz"
```

Restart DeepSeek Harness, then open **Settings → WorkBuddy**.

Use a `file:` tarball, not `link:` — the desktop app rewrites `package.json` on boot and prunes `link:` dependencies.

### Building a tarball

`engine/python` (portable Python 3.12 + pip + the farmer deps) is a build artefact and is **not** in the repo. To build a self-contained tarball, drop a portable Python there first:

```
engine/python/python.exe
engine/python/Lib/site-packages/  # pip install patchright PyYAML httpx[socks] pyotp rich playwright
```

then run `npm pack`. Without it the tarball still works, but the first sign-up has to install the deps with the machine's own Python.

## First run

1. `WORKBUDDY_API_KEY` is written to `~/.dsh/.credentials.yaml` if missing — restart dsh once so it is picked up.
2. The gateway starts on `http://127.0.0.1:8788` by itself.
3. Its admin password is provisioned automatically: a fresh gateway accepts the built-in default, the plugin logs in, rotates it to a random value and stores it in `~/.dsh/workbuddy/config.json`. No panel to set up, no password to type.
4. `cordis.patch.yml` already registers the provider and the models.

## Panel

**Accounts** — add by OAuth, import/export JSON, per-row enable/disable/delete. Credit refreshes from disk every 3 s and from upstream on demand.

**Gmail pool** — one line per account:

```
user@gmail.com|password|TOTP_SECRET
```

`Add to pool` appends lines (duplicates and lines without `@` are skipped). `Buy 1 mail` buys a Gmail from Gmailvip and appends it in the same format. Accounts without a 2FA secret are rejected at purchase time — Google blocks them and the farmer has no code to answer. Each row has a delete button.

**Settings** — referral code, credit threshold, Gmailvip key and product, auto sign-up toggle, free-models-first toggle, proxy list and the proxy master switch. The language switch (EN / VI / 中文) sits in the header; it defaults to English.

## Auto sign-up

```
mail (pool or Gmailvip) → open referral link → Google OAuth (password + TOTP)
    → one chat message with model Max → hand the account to the gateway
```

The pool line is consumed afterwards so the same Gmail is never reused. A 2FA secret is the reliable path; password-only accounts get blocked by Google on a cold profile.

## Model fallback

Free models are the ones billed at `x0.00`. Each free model falls back to its own paid variant:

```
hy4flash-free        -> hy4flash
hy3                  -> hy4std
deepseek-v4.1-flash  -> deepseek-v4.1-flash-sg
```

- A quota hit cools only the pair **(account × model)** for that 24 h window.
- The request is retried across every eligible account before the model changes.
- When the paid variant is exhausted too, the request fails instead of switching to another model.

Pick the free model in the dsh picker; the switch happens on its own.

## Files

| Path | Contents |
|---|---|
| `~/.dsh/workbuddy/config.json` | plugin settings |
| `~/.dsh/workbuddy/exports/` | JSON exports |
| `engine/wb/accounts/<uid>.json` | gateway account store — back this up |
| `engine/wb/data/usage.jsonl` | per-request usage |
| `engine/farmer/data/gmail_pool.txt` | Gmail pool |

## Troubleshooting

| Symptom | Fix |
|---|---|
| `FAIL_GOOGLE_CHALLENGE` | account has no TOTP secret, or the profile is cold — use a 2FA mail |
| Gateway stays `pending` after sign-up | the hand-off browser did not reach Google — check the proxy exit and retry |
| Panel shows fewer accounts than the gateway | two gateways running from different checkouts — keep one |
| Model list truncated | `node scripts/gen-patch.mjs` |
| `No module named 'yaml'` | farmer deps missing — installed automatically on the first sign-up |

## License

MIT.
